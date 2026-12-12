from collections import OrderedDict
from dataclasses import dataclass
import hashlib
import ipaddress
import os
from pathlib import Path
import queue
import re
import socket
import tempfile
import threading
import time
from typing import Callable, Optional, Sequence, Tuple
from urllib.parse import unquote, urljoin, urlparse

import requests

import config
from utils.logger import get_logger

logger = get_logger("avatar_history")

FETCH_STATUS_PENDING = 'pending'
FETCH_STATUS_CACHED = 'cached'
FETCH_STATUS_FAILED = 'failed'
VALID_FETCH_STATUSES = frozenset({
    FETCH_STATUS_PENDING,
    FETCH_STATUS_CACHED,
    FETCH_STATUS_FAILED,
})
ALLOWED_IMAGE_EXTENSIONS = ('jpg', 'png', 'webp', 'gif')
REDIRECT_STATUS_CODES = frozenset({301, 302, 303, 307, 308})
MAX_DOWNLOAD_REDIRECTS = 3
MAX_DOWNLOAD_RETRIES = 3
BASE_RETRY_COOLDOWN_SECONDS = 60.0

_LEADING_AVATAR_PREFIX_RE = re.compile(r'^(?:img/)?(?:aweme/)?(?:\d+x\d+/)?')
_BYTEDANCE_TEMPLATE_SUFFIX_RE = re.compile(r'~(?:c\d+_|tplv-|noop)[^/]*$')
_SAFE_SEGMENT_RE = re.compile(r'^[A-Za-z0-9._-]+$')


@dataclass(frozen=True)
class AvatarObservation:
    source_url: str
    avatar_uri: Optional[str] = None


@dataclass(frozen=True)
class _DownloadJob:
    user_id: str
    avatar_key: str
    source_url: str


def is_trackable_user_id(user_id: Optional[str]) -> bool:
    if not isinstance(user_id, str):
        return False
    cleaned = user_id.strip()
    if not cleaned:
        return False
    return not cleaned.lower().startswith('anon_')


def _validate_http_url(url: Optional[str]) -> Optional[str]:
    if not isinstance(url, str):
        return None
    cleaned = url.strip()
    if not cleaned or any(ch.isspace() or ord(ch) < 32 for ch in cleaned):
        return None
    try:
        parsed = urlparse(cleaned)
    except ValueError:
        return None
    if parsed.scheme.lower() not in ('http', 'https') or not parsed.hostname:
        return None
    if parsed.username is not None or parsed.password is not None:
        return None
    return cleaned


def _is_public_ip(value: str) -> bool:
    try:
        addr = ipaddress.ip_address(value)
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    return (
        addr.is_global
        and not addr.is_private
        and not addr.is_loopback
        and not addr.is_link_local
        and not addr.is_multicast
        and not addr.is_reserved
        and not addr.is_unspecified
    )


def _host_matches_allowlist(hostname: str, allowed_hosts: Sequence[str]) -> bool:
    host = hostname.strip().lower().rstrip('.')
    if not host or host == 'localhost' or host.endswith('.localhost'):
        return False
    try:
        ipaddress.ip_address(host)
        return False
    except ValueError:
        pass
    for suffix in allowed_hosts:
        clean_suffix = suffix.strip().lower().lstrip('.').rstrip('.')
        if not clean_suffix:
            continue
        if host == clean_suffix or host.endswith('.' + clean_suffix):
            return True
    return False


def _validate_download_target(
    url: Optional[str],
    *,
    allowed_hosts: Sequence[str],
    resolve_host_ips: bool = True,
) -> Optional[str]:
    valid_url = _validate_http_url(url)
    if not valid_url:
        return None
    parsed = urlparse(valid_url)
    try:
        port = parsed.port
    except ValueError:
        return None
    if port not in (None, 80, 443):
        return None
    hostname = (parsed.hostname or '').strip().lower().rstrip('.')
    if not _host_matches_allowlist(hostname, allowed_hosts):
        return None
    if resolve_host_ips:
        connect_port = port or (443 if parsed.scheme.lower() == 'https' else 80)
        try:
            infos = socket.getaddrinfo(hostname, connect_port, type=socket.SOCK_STREAM)
        except OSError:
            return None
        resolved_ips = {info[4][0] for info in infos if info and info[4]}
        if not resolved_ips or any(not _is_public_ip(ip) for ip in resolved_ips):
            return None
    return valid_url


def extract_avatar_from_proto(user_proto) -> Optional[AvatarObservation]:
    if user_proto is None:
        return None
    fallback_uri = None
    for attr in ('avatar_thumb', 'avatar_medium'):
        image_proto = getattr(user_proto, attr, None)
        if image_proto is None:
            continue
        raw_uri = getattr(image_proto, 'uri', None)
        clean_uri = raw_uri.strip() if isinstance(raw_uri, str) and raw_uri.strip() else None
        if fallback_uri is None and clean_uri:
            fallback_uri = clean_uri
        urls = getattr(image_proto, 'url_list_list', None) or ()
        for candidate in urls:
            valid_url = _validate_http_url(candidate)
            if valid_url:
                return AvatarObservation(
                    source_url=valid_url,
                    avatar_uri=clean_uri or fallback_uri,
                )
    return None


def _normalize_avatar_token(raw_token: str) -> str:
    token = re.sub(r'/+', '/', raw_token.strip()).lstrip('/')
    if not token:
        return ''
    stripped = _LEADING_AVATAR_PREFIX_RE.sub('', token, count=1)
    if stripped:
        token = stripped
    without_tpl = _BYTEDANCE_TEMPLATE_SUFFIX_RE.sub('', token)
    if without_tpl and not without_tpl.endswith('/'):
        token = without_tpl
    return token


def normalize_avatar_key(source_url: Optional[str], avatar_uri: Optional[str] = None) -> Optional[str]:
    """生成稳定的 40 位 SHA-256 头像去重键，忽略 CDN 边缘域名、尺寸段与过期签名参数。"""
    valid_url = _validate_http_url(source_url)
    if not valid_url:
        return None

    token = ''
    if isinstance(avatar_uri, str) and avatar_uri.strip():
        token = _normalize_avatar_token(avatar_uri)

    if not token:
        parsed = urlparse(valid_url)
        decoded_path = unquote(parsed.path or '')
        token = _normalize_avatar_token(decoded_path)
        if not token:
            token = parsed.netloc.lower()

    if not token:
        return None
    return hashlib.sha256(token.encode('utf-8')).hexdigest()[:40]


def is_safe_relative_avatar_path(local_path: Optional[str]) -> bool:
    if not isinstance(local_path, str):
        return False
    if not local_path or local_path.startswith('/') or '\\' in local_path or '\x00' in local_path:
        return False
    parts = local_path.split('/')
    if any(not seg or seg in ('.', '..') or not _SAFE_SEGMENT_RE.fullmatch(seg) for seg in parts):
        return False
    return True


def resolve_avatar_url(
    local_path: Optional[str],
    source_url: Optional[str],
    cache_dir: Path,
) -> Tuple[Optional[str], bool]:
    if is_safe_relative_avatar_path(local_path):
        try:
            root = Path(cache_dir).resolve()
            target = (root / local_path).resolve()
            if target != root and target.is_relative_to(root) and target.is_file():
                return f'/avatar_img/{local_path}', True
        except (OSError, ValueError):
            pass
    return source_url, False


def _detect_image_extension(
    content_type: str,
    payload: bytes,
    *,
    max_bytes: Optional[int] = None,
) -> Optional[str]:
    limit = config.AVATAR_CACHE_MAX_BYTES if max_bytes is None else int(max_bytes)
    if not isinstance(payload, (bytes, bytearray)) or len(payload) == 0 or len(payload) > limit:
        return None
    media_type = (content_type or '').split(';', 1)[0].strip().lower()
    if not media_type.startswith('image/'):
        return None
    raw = bytes(payload)
    if raw.startswith(b'\xff\xd8\xff'):
        return 'jpg'
    if raw.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'png'
    if raw.startswith((b'GIF87a', b'GIF89a')):
        return 'gif'
    if len(raw) >= 12 and raw[:4] == b'RIFF' and raw[8:12] == b'WEBP':
        return 'webp'
    return None


class AvatarHistoryService:
    def __init__(
        self,
        data_service,
        *,
        cache_dir: Optional[Path] = None,
        enabled: Optional[bool] = None,
        local_cache_enabled: Optional[bool] = None,
        max_bytes: Optional[int] = None,
        allowed_hosts: Optional[Sequence[str]] = None,
        downloader: Optional[Callable[[str], Optional[Tuple[str, bytes]]]] = None,
        dedupe_max_entries: int = 20000,
        dedupe_ttl_seconds: float = 6 * 3600,
        queue_maxsize: int = 512,
        request_timeout: float = 8.0,
        max_retries: int = MAX_DOWNLOAD_RETRIES,
        retry_base_cooldown: float = BASE_RETRY_COOLDOWN_SECONDS,
    ):
        self.data_service = data_service
        self.cache_dir = Path(cache_dir if cache_dir is not None else config.AVATAR_CACHE_DIR)
        self.enabled = config.AVATAR_HISTORY_ENABLED if enabled is None else bool(enabled)
        self.local_cache_enabled = (
            config.AVATAR_LOCAL_CACHE_ENABLED
            if local_cache_enabled is None
            else bool(local_cache_enabled)
        )
        self.max_bytes = int(max_bytes if max_bytes is not None else config.AVATAR_CACHE_MAX_BYTES)
        self.allowed_hosts = tuple(
            allowed_hosts if allowed_hosts is not None else config.AVATAR_ALLOWED_HOSTS
        )
        self._downloader = downloader
        self._dedupe_max_entries = max(1, int(dedupe_max_entries))
        self._dedupe_ttl_seconds = max(0.0, float(dedupe_ttl_seconds))
        self._request_timeout = float(request_timeout)
        self._max_retries = max(1, int(max_retries))
        self._retry_base_cooldown = max(0.0, float(retry_base_cooldown))

        self._state_lock = threading.Lock()
        self._recent_by_user: OrderedDict[str, Tuple[str, float, Optional[str], str]] = OrderedDict()
        self._failed_attempts: OrderedDict[Tuple[str, str], Tuple[int, str, float]] = OrderedDict()

        self._queue: queue.Queue = queue.Queue(maxsize=max(1, int(queue_maxsize)))
        self._cond = threading.Condition()
        self._in_flight = set()
        self._pending_tasks = 0
        self._dropped_count = 0
        self._worker_thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._closed = False

    @property
    def dropped_count(self) -> int:
        with self._cond:
            return self._dropped_count

    def observe(
        self,
        user_id: Optional[str],
        source_url: Optional[str],
        avatar_uri: Optional[str] = None,
        user_name: Optional[str] = None,
        observed_at=None,
    ):
        """记录一次头像观测；连续重复命中 LRU 直接跳过写库，首次、切换头像或可重试失败时异步下载。"""
        if not self.enabled or not is_trackable_user_id(user_id):
            return None
        valid_url = _validate_http_url(source_url)
        if not valid_url:
            return None
        avatar_key = normalize_avatar_key(valid_url, avatar_uri)
        if not avatar_key:
            return None

        clean_user_id = user_id.strip()[:50]
        clean_uri = avatar_uri.strip()[:255] if isinstance(avatar_uri, str) and avatar_uri.strip() else None
        clean_name = user_name[:100] if isinstance(user_name, str) and user_name.strip() else None

        now = time.monotonic()
        with self._state_lock:
            prev_entry = self._recent_by_user.get(clean_user_id)
            if prev_entry is not None:
                prev_key, seen_ts, prev_name, prev_url = prev_entry
                same_avatar = prev_key == avatar_key
                same_name = clean_name is None or clean_name == prev_name
                within_ttl = (now - seen_ts) < self._dedupe_ttl_seconds
                failed_retry_ready = self._can_retry_failed_locked(
                    (clean_user_id, avatar_key), valid_url, now
                )
                if same_avatar and same_name and within_ttl and not failed_retry_ready:
                    self._recent_by_user.move_to_end(clean_user_id)
                    return None

        record = self.data_service.record_user_avatar(
            user_id=clean_user_id,
            avatar_key=avatar_key,
            source_url=valid_url,
            avatar_uri=clean_uri,
            observed_user_name=clean_name,
            observed_at=observed_at,
        )
        if record is None:
            return None

        stored_name = clean_name or record.observed_user_name
        with self._state_lock:
            self._recent_by_user[clean_user_id] = (avatar_key, now, stored_name, valid_url)
            self._recent_by_user.move_to_end(clean_user_id)
            while len(self._recent_by_user) > self._dedupe_max_entries:
                self._recent_by_user.popitem(last=False)

        if self.local_cache_enabled and self._needs_local_cache(record, clean_user_id, avatar_key, valid_url, now):
            self._enqueue_download(clean_user_id, avatar_key, valid_url)
        return record

    def _can_retry_failed_locked(
        self,
        job_key: Tuple[str, str],
        source_url: str,
        now: float,
    ) -> bool:
        entry = self._failed_attempts.get(job_key)
        if entry is None:
            return False
        attempts, last_failed_url, next_retry_ts = entry
        if attempts >= self._max_retries:
            return False
        return source_url != last_failed_url or now >= next_retry_ts

    def _record_failure(self, user_id: str, avatar_key: str, source_url: str) -> None:
        job_key = (user_id, avatar_key)
        now = time.monotonic()
        with self._state_lock:
            prev = self._failed_attempts.get(job_key)
            attempts = (prev[0] if prev else 0) + 1
            cooldown = self._retry_base_cooldown * (3 ** max(0, attempts - 1))
            self._failed_attempts[job_key] = (attempts, source_url, now + cooldown)
            self._failed_attempts.move_to_end(job_key)
            while len(self._failed_attempts) > self._dedupe_max_entries:
                self._failed_attempts.popitem(last=False)

    def _clear_failure(self, user_id: str, avatar_key: str) -> None:
        with self._state_lock:
            self._failed_attempts.pop((user_id, avatar_key), None)

    def _needs_local_cache(
        self,
        record,
        user_id: str,
        avatar_key: str,
        source_url: str,
        now: float,
    ) -> bool:
        if record.fetch_status == FETCH_STATUS_CACHED:
            _, file_exists = resolve_avatar_url(record.local_path, source_url, self.cache_dir)
            return not file_exists
        if record.fetch_status == FETCH_STATUS_PENDING:
            return True
        if record.fetch_status == FETCH_STATUS_FAILED:
            with self._state_lock:
                entry = self._failed_attempts.get((user_id, avatar_key))
                if entry is None:
                    return True
                return self._can_retry_failed_locked((user_id, avatar_key), source_url, now)
        return False

    def _enqueue_download(self, user_id: str, avatar_key: str, source_url: str) -> bool:
        job_key = (user_id, avatar_key)
        with self._cond:
            if self._closed or self._stop_event.is_set() or not self.local_cache_enabled or job_key in self._in_flight:
                return False
            try:
                self._queue.put_nowait(_DownloadJob(
                    user_id=user_id,
                    avatar_key=avatar_key,
                    source_url=source_url,
                ))
            except queue.Full:
                self._dropped_count += 1
                logger.debug(f"头像缓存队列已满，跳过排队: user_id={user_id}, key={avatar_key[:8]}")
                return False
            self._in_flight.add(job_key)
            self._pending_tasks += 1
            if self._worker_thread is None or not self._worker_thread.is_alive():
                self._worker_thread = threading.Thread(
                    target=self._worker_loop,
                    daemon=True,
                    name='avatar-cache-worker',
                )
                self._worker_thread.start()
            return True

    def _find_existing_cached_relpath(self, avatar_key: str) -> Optional[str]:
        subdir = self.cache_dir / avatar_key[:2]
        for ext in ALLOWED_IMAGE_EXTENSIONS:
            candidate = subdir / f'{avatar_key}.{ext}'
            if candidate.is_file():
                return f'{avatar_key[:2]}/{avatar_key}.{ext}'
        return None

    def _default_download(self, source_url: str) -> Optional[Tuple[str, bytes]]:
        proxies = config.get_proxy_config()
        resolve_ips = proxies is None
        current_url = _validate_download_target(
            source_url,
            allowed_hosts=self.allowed_hosts,
            resolve_host_ips=resolve_ips,
        )
        if not current_url:
            return None

        headers = {'User-Agent': config.WS_USER_AGENT}
        for _ in range(MAX_DOWNLOAD_REDIRECTS + 1):
            if self._stop_event.is_set():
                return None
            with requests.get(
                current_url,
                stream=True,
                timeout=self._request_timeout,
                proxies=proxies,
                headers=headers,
                allow_redirects=False,
            ) as resp:
                if resp.status_code in REDIRECT_STATUS_CODES:
                    location = resp.headers.get('Location')
                    if not location:
                        return None
                    next_url = urljoin(current_url, location.strip())
                    current_url = _validate_download_target(
                        next_url,
                        allowed_hosts=self.allowed_hosts,
                        resolve_host_ips=resolve_ips,
                    )
                    if not current_url:
                        return None
                    continue

                if resp.status_code != 200:
                    return None
                content_length = resp.headers.get('Content-Length')
                if content_length:
                    try:
                        if int(content_length) > self.max_bytes:
                            return None
                    except (ValueError, TypeError):
                        pass
                content_type = resp.headers.get('Content-Type', '')
                chunks = bytearray()
                for chunk in resp.iter_content(chunk_size=16384):
                    if self._stop_event.is_set():
                        return None
                    if not chunk:
                        continue
                    chunks.extend(chunk)
                    if len(chunks) > self.max_bytes:
                        return None
                return content_type, bytes(chunks)
        return None

    def _write_atomic(self, avatar_key: str, ext: str, payload: bytes) -> str:
        subdir = self.cache_dir / avatar_key[:2]
        subdir.mkdir(parents=True, exist_ok=True)
        final_path = subdir / f'{avatar_key}.{ext}'
        rel_path = f'{avatar_key[:2]}/{avatar_key}.{ext}'
        tmp_path = None
        try:
            with tempfile.NamedTemporaryFile(
                mode='wb',
                dir=subdir,
                prefix=f'.{avatar_key}.',
                suffix='.tmp',
                delete=False,
            ) as tmp_file:
                tmp_path = tmp_file.name
                tmp_file.write(payload)
                tmp_file.flush()
            os.replace(tmp_path, final_path)
            tmp_path = None
            return rel_path
        finally:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass

    def cache_record(self, user_id: str, avatar_key: str, source_url: str) -> str:
        """缓存单条历史头像记录到本地并返回结果状态：hit_disk / downloaded / failed / stopped。"""
        if self._stop_event.is_set():
            return 'stopped'
        existing_rel = self._find_existing_cached_relpath(avatar_key)
        if existing_rel:
            self._clear_failure(user_id, avatar_key)
            self.data_service.mark_user_avatar_cache_result(
                user_id,
                avatar_key,
                local_path=existing_rel,
                fetch_status=FETCH_STATUS_CACHED,
            )
            return 'hit_disk'

        fetch_fn = self._downloader if self._downloader is not None else self._default_download
        try:
            result = fetch_fn(source_url)
        except Exception as exc:
            logger.debug(f"下载用户头像失败（已降级远端链接）: user_id={user_id}, error={exc}")
            result = None

        if self._stop_event.is_set():
            return 'stopped'

        if not result or not isinstance(result, tuple) or len(result) != 2:
            self._record_failure(user_id, avatar_key, source_url)
            self.data_service.mark_user_avatar_cache_result(
                user_id,
                avatar_key,
                fetch_status=FETCH_STATUS_FAILED,
            )
            return 'failed'

        content_type, payload = result
        ext = _detect_image_extension(content_type, payload, max_bytes=self.max_bytes)
        if ext is None:
            self._record_failure(user_id, avatar_key, source_url)
            self.data_service.mark_user_avatar_cache_result(
                user_id,
                avatar_key,
                fetch_status=FETCH_STATUS_FAILED,
            )
            return 'failed'

        try:
            rel_path = self._write_atomic(avatar_key, ext, bytes(payload))
        except OSError as exc:
            logger.warning(f"写入本地头像缓存失败: key={avatar_key[:8]}, error={exc}")
            self._record_failure(user_id, avatar_key, source_url)
            self.data_service.mark_user_avatar_cache_result(
                user_id,
                avatar_key,
                fetch_status=FETCH_STATUS_FAILED,
            )
            return 'failed'

        if self._stop_event.is_set():
            return 'stopped'

        self._clear_failure(user_id, avatar_key)
        self.data_service.mark_user_avatar_cache_result(
            user_id,
            avatar_key,
            local_path=rel_path,
            fetch_status=FETCH_STATUS_CACHED,
        )
        return 'downloaded'

    def _process_job(self, job: _DownloadJob) -> None:
        self.cache_record(job.user_id, job.avatar_key, job.source_url)

    def _worker_loop(self) -> None:
        while True:
            job = self._queue.get()
            if job is None:
                self._queue.task_done()
                break
            try:
                self._process_job(job)
            except Exception as exc:
                logger.debug(f"处理头像缓存任务异常（已忽略）: {exc}")
            finally:
                with self._cond:
                    self._in_flight.discard((job.user_id, job.avatar_key))
                    self._pending_tasks = max(0, self._pending_tasks - 1)
                    self._cond.notify_all()
                self._queue.task_done()

    def flush(self, timeout: float = 5.0) -> bool:
        with self._cond:
            drained = self._cond.wait_for(lambda: self._pending_tasks == 0, timeout=timeout)
            return drained and self._dropped_count == 0

    def close(self, timeout: float = 5.0) -> bool:
        with self._cond:
            if not self._closed:
                self._closed = True
                self._stop_event.set()
            worker = self._worker_thread
            dropped = 0
            while True:
                try:
                    item = self._queue.get_nowait()
                except queue.Empty:
                    break
                if item is not None:
                    self._in_flight.discard((item.user_id, item.avatar_key))
                    dropped += 1
                self._queue.task_done()
            if dropped:
                self._dropped_count += dropped
                self._pending_tasks = max(0, self._pending_tasks - dropped)
                self._cond.notify_all()

        if worker is None or not worker.is_alive():
            return True

        try:
            self._queue.put(None, timeout=0.5)
        except queue.Full:
            pass

        if worker is not threading.current_thread():
            worker.join(timeout=timeout)
        return not worker.is_alive()
