"""
多 Cookie 池与轮询调度框架

提供可扩展的 Cookie 凭证池、策略化轮询分发、独立测活与失活自动切换能力：
- 存储层 (`CookiePoolStore` / `JsonFileCookiePoolStore`)：默认以 0600 权限原子写入 data/cookie_pool.json，
  可替换为数据库或加密存储后端。
- 策略层 (`CookieSelectionStrategy`)：内置 round_robin / least_loaded / failover 三种策略，
  通过 `register_strategy()` 注册自定义轮询策略。
- 运行时状态：跟踪每个 Cookie 的健康状态、账号 ID、冷却期、调用次数与房间绑定关系，
  公开 API 永远只返回脱敏元数据，不暴露 Cookie 明文。
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import os
import re
import secrets
import tempfile
import threading
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Set
from urllib.parse import urlparse

import config
from models.database import get_china_now
from services import cookie_health
from services.cookie_health import CookieProbeResult
from utils.logger import get_logger

logger = get_logger("cookie_pool")

MAX_COOKIE_LENGTH = 50000
MAX_LABEL_LENGTH = 64
MAX_NOTE_LENGTH = 200
MAX_USER_AGENT_LENGTH = 512
MAX_COOLDOWN_SECONDS = 86400

_PREVIEW_KEYS = ('sessionid', 'sessionid_ss', 'sid_tt', 'sid_guard', 'uid_tt', 'ttwid')
_ACCOUNT_ID_RE = re.compile(r'id=(\d+)')


def normalize_cookie(value: str) -> str:
    """统一浏览器复制的 Cookie 请求头与多行格式。"""
    return re.sub(r'^cookie:\s*', '', ' '.join(value.splitlines()).strip(), flags=re.IGNORECASE)


def cookie_fingerprint(cookie: str) -> str:
    """生成不可逆短指纹，用于去重与变更识别。"""
    return hashlib.sha256(cookie.encode('utf-8')).hexdigest()[:12]


def _mask_token(token: str) -> str:
    token = token.strip()
    if len(token) <= 8:
        return '*' * len(token) if token else ''
    return f'{token[:4]}****{token[-4:]}'


def mask_cookie_summary(cookie: str) -> str:
    """生成安全的脱敏摘要（仅暴露首尾 4 位关键键），不泄露完整 Cookie。"""
    if not cookie:
        return ''
    pairs = {}
    for item in cookie.split(';'):
        if '=' not in item:
            continue
        k, v = item.split('=', 1)
        k = k.strip()
        if k and k not in pairs:
            pairs[k] = v.strip()
    for key in _PREVIEW_KEYS:
        if pairs.get(key):
            return f'{key}={_mask_token(pairs[key])}'
    return _mask_token(cookie)


def _is_valid_host(host: str) -> bool:
    if not isinstance(host, str) or not host or re.search(r'[@/\\\s]', host):
        return False
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        if re.fullmatch(r'[0-9.]+', host):
            return False
    if len(host) > 253:
        return False
    return all(
        re.fullmatch(r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?', label)
        for label in host.removesuffix('.').split('.')
    )


def validate_proxy_url(proxy_url: Optional[str]) -> Optional[str]:
    """校验可选独立代理地址（http/socks5://host:port）；空值返回 None。"""
    if proxy_url is None:
        return None
    if not isinstance(proxy_url, str):
        raise ValueError('代理地址必须为字符串')
    cleaned = proxy_url.strip()
    if not cleaned:
        return None
    parsed = urlparse(cleaned)
    if parsed.scheme not in ('http', 'socks5'):
        raise ValueError('代理协议仅支持 http 或 socks5')
    if parsed.username is not None or parsed.password is not None:
        raise ValueError('暂不支持在代理地址中内嵌账号密码')
    if not parsed.hostname or not _is_valid_host(parsed.hostname):
        raise ValueError('代理主机名或 IP 无效')
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError('代理端口必须为 1-65535 的整数') from exc
    if port is None or not 1 <= port <= 65535:
        raise ValueError('代理端口必须为 1-65535 的整数')
    if parsed.path not in ('', '/') or parsed.query or parsed.fragment:
        raise ValueError('代理地址不能包含路径或查询参数')
    return f'{parsed.scheme}://{parsed.hostname}:{port}'


def proxy_url_to_requests_proxies(proxy_url: Optional[str]) -> Optional[dict]:
    if not proxy_url:
        return config.get_proxy_config()
    return {'http': proxy_url, 'https': proxy_url}


def _now_str() -> str:
    return get_china_now().strftime('%Y-%m-%d %H:%M:%S')


def _extract_account_id(result: CookieProbeResult) -> Optional[str]:
    if getattr(result, 'account_id', None):
        return str(result.account_id)
    match = _ACCOUNT_ID_RE.search(result.detail or '')
    return match.group(1) if match else None


@dataclass(frozen=True)
class CookieLease:
    """一次选中的 Cookie 凭证快照，供爬虫连接或状态轮询使用。"""
    cookie_id: Optional[str]
    label: str
    cookie: str
    user_agent: Optional[str] = None
    proxy_url: Optional[str] = None


@dataclass
class CookieEntry:
    """Cookie 池中的单个凭证条目。"""
    id: str
    label: str
    cookie: str
    enabled: bool = True
    weight: int = 1
    user_agent: Optional[str] = None
    proxy_url: Optional[str] = None
    note: str = ''
    created_at: str = field(default_factory=_now_str)
    updated_at: str = field(default_factory=_now_str)

    # 运行时健康与调度状态
    status: str = 'unknown'  # unknown / healthy / suspect / dead
    account_id: Optional[str] = None
    fail_count: int = 0
    last_check_time: Optional[str] = None
    last_ok_time: Optional[str] = None
    last_error: Optional[str] = None
    last_trigger: Optional[str] = None
    cooldown_until: Optional[float] = None
    use_count: int = 0
    last_used_at: Optional[str] = None

    def is_cooling_down(self, now: Optional[float] = None) -> bool:
        if self.cooldown_until is None:
            return False
        current = time.time() if now is None else now
        return self.cooldown_until > current

    def is_eligible(self, now: Optional[float] = None) -> bool:
        return bool(self.enabled and self.cookie and self.status != 'dead' and not self.is_cooling_down(now))

    def to_lease(self) -> CookieLease:
        return CookieLease(
            cookie_id=self.id,
            label=self.label,
            cookie=self.cookie,
            user_agent=self.user_agent,
            proxy_url=self.proxy_url,
        )

    def to_public_dict(self, bound_rooms: Optional[List[str]] = None, now: Optional[float] = None) -> dict:
        current = time.time() if now is None else now
        remaining = 0
        if self.cooldown_until is not None and self.cooldown_until > current:
            remaining = int(self.cooldown_until - current)
        rooms = list(bound_rooms or [])
        return {
            'id': self.id,
            'label': self.label,
            'enabled': self.enabled,
            'weight': self.weight,
            'user_agent': self.user_agent,
            'proxy_url': self.proxy_url,
            'note': self.note,
            'length': len(self.cookie),
            'masked_preview': mask_cookie_summary(self.cookie),
            'fingerprint': cookie_fingerprint(self.cookie),
            'status': self.status,
            'account_id': self.account_id,
            'fail_count': self.fail_count,
            'in_cooldown': remaining > 0,
            'cooldown_remaining_seconds': remaining,
            'last_check_time': self.last_check_time,
            'last_ok_time': self.last_ok_time,
            'last_error': self.last_error,
            'last_trigger': self.last_trigger,
            'use_count': self.use_count,
            'last_used_at': self.last_used_at,
            'bound_rooms': rooms,
            'bound_room_count': len(rooms),
            'created_at': self.created_at,
            'updated_at': self.updated_at,
        }

    def to_storage_dict(self) -> dict:
        return {
            'id': self.id,
            'label': self.label,
            'cookie': self.cookie,
            'enabled': self.enabled,
            'weight': self.weight,
            'user_agent': self.user_agent,
            'proxy_url': self.proxy_url,
            'note': self.note,
            'account_id': self.account_id,
            'created_at': self.created_at,
            'updated_at': self.updated_at,
        }

    @classmethod
    def from_storage_dict(cls, data: dict) -> 'CookieEntry':
        cookie = normalize_cookie(str(data.get('cookie') or ''))
        entry_id = str(data.get('id') or f'ck_{secrets.token_hex(6)}')
        label = str(data.get('label') or '').strip() or f'Cookie-{entry_id[-4:]}'
        raw_weight = data.get('weight', 1)
        weight = raw_weight if isinstance(raw_weight, int) and not isinstance(raw_weight, bool) and 1 <= raw_weight <= 100 else 1
        user_agent = (str(data.get('user_agent')).strip() or None) if data.get('user_agent') else None
        raw_proxy = data.get('proxy_url')
        try:
            proxy_url = validate_proxy_url(raw_proxy) if raw_proxy else None
        except ValueError:
            proxy_url = None
        return cls(
            id=entry_id,
            label=label[:MAX_LABEL_LENGTH],
            cookie=cookie,
            enabled=bool(data.get('enabled', True)),
            weight=weight,
            user_agent=user_agent[:MAX_USER_AGENT_LENGTH] if user_agent else None,
            proxy_url=proxy_url,
            note=str(data.get('note') or '').strip()[:MAX_NOTE_LENGTH],
            account_id=str(data['account_id']) if data.get('account_id') else None,
            created_at=str(data.get('created_at') or _now_str()),
            updated_at=str(data.get('updated_at') or _now_str()),
        )


# ==================== 扩展点 1：可插拔轮询策略 ====================

@dataclass(frozen=True)
class SelectionContext:
    """策略选路上下文。后续扩展（如按房间固定、权重、时段策略）可基于此上下文决策。"""
    purpose: str  # 'room_connect' | 'status_poll' | 'general'
    live_id: Optional[str]
    room_loads: Dict[str, int]
    cursor: int
    exclude_ids: Set[str]


class CookieSelectionStrategy(ABC):
    """Cookie 选择策略抽象基类。"""
    name: str
    label: str
    description: str

    @abstractmethod
    def select(self, candidates: List[CookieEntry], context: SelectionContext) -> Optional[CookieEntry]:
        """从候选 Cookie 中选择一个条目；无可用候选时返回 None。"""


class RoundRobinStrategy(CookieSelectionStrategy):
    """顺序轮询：每次请求或新房间连接依次轮换到下一个可用 Cookie。"""
    name = 'round_robin'
    label = '顺序轮询'
    description = '按顺序依次分配可用 Cookie，均衡分摊状态探测与新连接请求。'

    def select(self, candidates: List[CookieEntry], context: SelectionContext) -> Optional[CookieEntry]:
        if not candidates:
            return None
        return candidates[context.cursor % len(candidates)]


class LeastLoadedStrategy(CookieSelectionStrategy):
    """最少负载：优先选择当前绑定房间最少、使用次数最低的 Cookie。"""
    name = 'least_loaded'
    label = '最少负载'
    description = '优先分配给当前挂载直播间最少的 Cookie，适合同时监控多个直播间。'

    def select(self, candidates: List[CookieEntry], context: SelectionContext) -> Optional[CookieEntry]:
        if not candidates:
            return None
        indexed = list(enumerate(candidates))
        # 按 (已绑定房间数, 累计使用次数, 轮询偏移序) 排序，兼顾负载与均匀性
        n = len(candidates)
        offset = context.cursor % n
        indexed.sort(key=lambda pair: (
            context.room_loads.get(pair[1].id, 0),
            pair[1].use_count,
            (pair[0] - offset) % n,
        ))
        return indexed[0][1]


class FailoverStrategy(CookieSelectionStrategy):
    """主备切换：固定优先使用排在最前的可用 Cookie，失活或冷却时自动顺延。"""
    name = 'failover'
    label = '主备切换'
    description = '优先使用主 Cookie；主 Cookie 失活、停用或冷却时自动切换至下一个备用 Cookie。'

    def select(self, candidates: List[CookieEntry], context: SelectionContext) -> Optional[CookieEntry]:
        return candidates[0] if candidates else None


SELECTION_STRATEGIES: Dict[str, CookieSelectionStrategy] = {}


def register_strategy(strategy: CookieSelectionStrategy) -> None:
    """注册自定义 Cookie 轮询策略。"""
    if not isinstance(strategy, CookieSelectionStrategy) or not strategy.name:
        raise ValueError('策略必须继承 CookieSelectionStrategy 且包含非空 name')
    SELECTION_STRATEGIES[strategy.name] = strategy


register_strategy(RoundRobinStrategy())
register_strategy(LeastLoadedStrategy())
register_strategy(FailoverStrategy())


# ==================== 扩展点 2：可替换持久化存储 ====================

class CookiePoolStore(ABC):
    """Cookie 池持久化存储抽象。"""

    @abstractmethod
    def load(self) -> Optional[dict]:
        """读取持久化数据；不存在时返回 None。"""

    @abstractmethod
    def save(self, payload: dict) -> None:
        """原子保存完整池配置与条目。"""


class JsonFileCookiePoolStore(CookiePoolStore):
    """本地私有 JSON 文件存储（0600 权限 + 临时文件原子替换）。"""

    def __init__(self, path: Path):
        self.path = Path(path)

    def load(self) -> Optional[dict]:
        if not self.path.exists():
            return None
        try:
            raw = self.path.read_text(encoding='utf-8')
            data = json.loads(raw)
            return data if isinstance(data, dict) else None
        except Exception as exc:
            logger.error(f'读取 Cookie 池存储文件失败 ({self.path.name}): {exc}')
            return None

    def save(self, payload: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = None
        try:
            with tempfile.NamedTemporaryFile(
                mode='w',
                encoding='utf-8',
                dir=self.path.parent,
                prefix='.cookie_pool.',
                delete=False,
            ) as tmp:
                temp_path = tmp.name
                os.chmod(temp_path, 0o600)
                json.dump(payload, tmp, ensure_ascii=False, indent=2)
                tmp.write('\n')
                tmp.flush()
                os.fsync(tmp.fileno())
            os.replace(temp_path, self.path)
        finally:
            if temp_path and os.path.exists(temp_path):
                os.unlink(temp_path)


# ==================== 核心服务：CookiePoolService ====================

class CookiePoolService:
    """
    多 Cookie 池核心管理器。
    负责条目增删改查、策略轮询分发、房间绑定跟踪、按条目测活与冷却管理。
    """

    def __init__(
        self,
        store: Optional[CookiePoolStore] = None,
        *,
        initial_cookie: str = '',
        strategy: Optional[str] = None,
        auto_failover: Optional[bool] = None,
        cooldown_seconds: Optional[int] = None,
    ):
        self._lock = threading.RLock()
        self._probe_lock = threading.Lock()
        self.store = store
        self._entries: List[CookieEntry] = []
        self._room_bindings: Dict[str, str] = {}  # live_id -> cookie_id
        self._cursor = 0

        default_strategy = strategy or getattr(config, 'COOKIE_POOL_STRATEGY', 'round_robin')
        self.strategy = default_strategy if default_strategy in SELECTION_STRATEGIES else 'round_robin'
        self.auto_failover = (
            bool(auto_failover)
            if auto_failover is not None
            else bool(getattr(config, 'COOKIE_POOL_AUTO_FAILOVER', True))
        )
        default_cd = (
            cooldown_seconds
            if cooldown_seconds is not None
            else int(getattr(config, 'COOKIE_POOL_COOLDOWN_SECONDS', 300))
        )
        self.cooldown_seconds = max(0, min(MAX_COOLDOWN_SECONDS, int(default_cd)))

        self._load_or_seed(initial_cookie)

    def _load_or_seed(self, initial_cookie: str) -> None:
        loaded = self.store.load() if self.store is not None else None
        if loaded is not None:
            saved_strategy = loaded.get('strategy')
            if isinstance(saved_strategy, str) and saved_strategy in SELECTION_STRATEGIES:
                self.strategy = saved_strategy
            if isinstance(loaded.get('auto_failover'), bool):
                self.auto_failover = loaded['auto_failover']
            saved_cd = loaded.get('cooldown_seconds')
            if isinstance(saved_cd, int) and not isinstance(saved_cd, bool) and 0 <= saved_cd <= MAX_COOLDOWN_SECONDS:
                self.cooldown_seconds = saved_cd

            seen_ids: Set[str] = set()
            seen_fps: Set[str] = set()
            for item in loaded.get('entries') or []:
                if not isinstance(item, dict):
                    continue
                entry = CookieEntry.from_storage_dict(item)
                if not entry.cookie:
                    continue
                fp = cookie_fingerprint(entry.cookie)
                if entry.id in seen_ids or fp in seen_fps:
                    continue
                seen_ids.add(entry.id)
                seen_fps.add(fp)
                self._entries.append(entry)
            return

        seed = normalize_cookie(initial_cookie or '')
        if seed:
            self._entries.append(CookieEntry(
                id=f'ck_{secrets.token_hex(6)}',
                label='默认 Cookie',
                cookie=seed,
                enabled=True,
                note='由 .env DOUYIN_COOKIE 自动导入',
            ))

    def _persist_locked(self) -> tuple[bool, Optional[str]]:
        if self.store is None:
            return True, None
        payload = {
            'version': 1,
            'strategy': self.strategy,
            'auto_failover': self.auto_failover,
            'cooldown_seconds': self.cooldown_seconds,
            'entries': [entry.to_storage_dict() for entry in self._entries],
        }
        try:
            self.store.save(payload)
            return True, None
        except Exception:
            logger.exception('写入 Cookie 池持久化文件失败，变更仅在当前运行时生效')
            return False, 'Cookie 池保存失败，仅在当前运行时生效'

    def _find_locked(self, cookie_id: str) -> Optional[CookieEntry]:
        for entry in self._entries:
            if entry.id == cookie_id:
                return entry
        return None

    def _room_loads_locked(self) -> Dict[str, int]:
        loads: Dict[str, int] = {}
        for cookie_id in self._room_bindings.values():
            loads[cookie_id] = loads.get(cookie_id, 0) + 1
        return loads

    def _rooms_by_cookie_locked(self) -> Dict[str, List[str]]:
        grouped: Dict[str, List[str]] = {}
        for live_id, cookie_id in self._room_bindings.items():
            grouped.setdefault(cookie_id, []).append(live_id)
        for rooms in grouped.values():
            rooms.sort()
        return grouped

    # -------- 基础查询 --------

    def has_entries(self) -> bool:
        with self._lock:
            return bool(self._entries)

    def has_enabled_entries(self) -> bool:
        with self._lock:
            return any(e.enabled and e.cookie for e in self._entries)

    def primary_cookie(self) -> str:
        """返回当前最优先的可用 Cookie，用于向后兼容同步 config.DOUYIN_COOKIE。"""
        with self._lock:
            now = time.time()
            for pred in (
                lambda e: e.is_eligible(now) and e.status == 'healthy',
                lambda e: e.is_eligible(now),
                lambda e: e.enabled and bool(e.cookie),
                lambda e: bool(e.cookie),
            ):
                for entry in self._entries:
                    if pred(entry):
                        return entry.cookie
            return ''

    def get_entry(self, cookie_id: str) -> Optional[CookieEntry]:
        with self._lock:
            return self._find_locked(cookie_id)

    def list_entries(self) -> List[dict]:
        with self._lock:
            now = time.time()
            by_cookie = self._rooms_by_cookie_locked()
            return [
                entry.to_public_dict(bound_rooms=by_cookie.get(entry.id, []), now=now)
                for entry in self._entries
            ]

    def summary(self) -> dict:
        with self._lock:
            now = time.time()
            by_cookie = self._rooms_by_cookie_locked()
            total = len(self._entries)
            enabled_entries = [e for e in self._entries if e.enabled and e.cookie]
            enabled_count = len(enabled_entries)
            healthy_count = sum(1 for e in enabled_entries if e.status == 'healthy' and not e.is_cooling_down(now))
            suspect_count = sum(1 for e in enabled_entries if e.status == 'suspect' and not e.is_cooling_down(now))
            dead_count = sum(1 for e in enabled_entries if e.status == 'dead')
            unknown_count = sum(1 for e in enabled_entries if e.status == 'unknown' and not e.is_cooling_down(now))
            cooling_count = sum(1 for e in enabled_entries if e.is_cooling_down(now))

            if enabled_count == 0:
                aggregate_status = 'unconfigured'
            elif healthy_count > 0:
                aggregate_status = 'healthy'
            elif suspect_count > 0:
                aggregate_status = 'suspect'
            elif dead_count == enabled_count:
                aggregate_status = 'dead'
            else:
                aggregate_status = 'unknown'

            return {
                'strategy': self.strategy,
                'available_strategies': [
                    {
                        'id': st.name,
                        'label': st.label,
                        'description': st.description,
                    }
                    for st in SELECTION_STRATEGIES.values()
                ],
                'auto_failover': self.auto_failover,
                'cooldown_seconds': self.cooldown_seconds,
                'total_count': total,
                'enabled_count': enabled_count,
                'healthy_count': healthy_count,
                'suspect_count': suspect_count,
                'dead_count': dead_count,
                'unknown_count': unknown_count,
                'cooling_count': cooling_count,
                'aggregate_status': aggregate_status,
                'entries': [
                    entry.to_public_dict(bound_rooms=by_cookie.get(entry.id, []), now=now)
                    for entry in self._entries
                ],
            }

    # -------- 选路与房间绑定 --------

    def acquire(
        self,
        purpose: str = 'general',
        live_id: Optional[str] = None,
        exclude_ids: Optional[Iterable[str]] = None,
    ) -> Optional[CookieLease]:
        """按当前轮询策略获取一个可用 Cookie 凭证；若池为空则兼容回退到 config.DOUYIN_COOKIE。"""
        excluded = set(exclude_ids or ())
        with self._lock:
            now = time.time()
            if not self._entries:
                fallback = (config.DOUYIN_COOKIE or '').strip()
                if not fallback:
                    return None
                return CookieLease(cookie_id=None, label='环境变量 Cookie', cookie=fallback)

            eligible = [
                entry for entry in self._entries
                if entry.id not in excluded and entry.is_eligible(now)
            ]
            if not eligible:
                return None

            # 优先从 healthy / unknown 中选择；仅当全部处于 suspect 时才降级选用 suspect
            preferred = [entry for entry in eligible if entry.status != 'suspect']
            candidates = preferred or eligible

            strategy = SELECTION_STRATEGIES.get(self.strategy) or SELECTION_STRATEGIES['round_robin']
            context = SelectionContext(
                purpose=purpose,
                live_id=live_id,
                room_loads=self._room_loads_locked(),
                cursor=self._cursor,
                exclude_ids=excluded,
            )
            chosen = strategy.select(candidates, context)
            if chosen is None:
                return None

            self._cursor += 1
            chosen.use_count += 1
            chosen.last_used_at = _now_str()
            if purpose == 'room_connect' and live_id:
                self._room_bindings[live_id] = chosen.id
            return chosen.to_lease()

    def bind_room(self, live_id: str, cookie_id: Optional[str]) -> None:
        with self._lock:
            if not cookie_id:
                self._room_bindings.pop(live_id, None)
            elif self._find_locked(cookie_id) is not None:
                self._room_bindings[live_id] = cookie_id

    def release_room(self, live_id: str) -> None:
        with self._lock:
            self._room_bindings.pop(live_id, None)

    def get_room_binding(self, live_id: str) -> Optional[str]:
        with self._lock:
            return self._room_bindings.get(live_id)

    def get_rooms_for_cookie(self, cookie_id: str) -> List[str]:
        with self._lock:
            return sorted(live_id for live_id, cid in self._room_bindings.items() if cid == cookie_id)

    def mark_cooldown(self, cookie_id: str, seconds: Optional[int] = None, reason: str = '') -> bool:
        with self._lock:
            entry = self._find_locked(cookie_id)
            if entry is None:
                return False
            duration = self.cooldown_seconds if seconds is None else max(0, min(MAX_COOLDOWN_SECONDS, int(seconds)))
            if duration <= 0:
                entry.cooldown_until = None
                return True
            entry.cooldown_until = time.time() + duration
            if reason:
                entry.last_error = reason
            logger.warning(f'Cookie [{entry.label}]({entry.id}) 进入冷却 {duration}s: {reason or "触发冷却"}')
            return True

    def clear_cooldown(self, cookie_id: str) -> bool:
        with self._lock:
            entry = self._find_locked(cookie_id)
            if entry is None:
                return False
            entry.cooldown_until = None
            return True

    # -------- CRUD 与配置管理 --------

    def add_entry(
        self,
        cookie: str,
        *,
        label: str = '',
        enabled: bool = True,
        weight: int = 1,
        user_agent: Optional[str] = None,
        proxy_url: Optional[str] = None,
        note: str = '',
    ) -> tuple[CookieEntry, bool, Optional[str]]:
        if not isinstance(cookie, str):
            raise ValueError('cookie 必须为字符串')
        normalized = normalize_cookie(cookie)
        if not normalized:
            raise ValueError('Cookie 不能为空')
        if len(normalized) > MAX_COOKIE_LENGTH:
            raise ValueError('Cookie 过长')
        if isinstance(weight, bool) or not isinstance(weight, int) or not 1 <= weight <= 100:
            raise ValueError('权重必须为 1-100 的整数')
        if not isinstance(enabled, bool):
            raise ValueError('enabled 必须为布尔值')
        cleaned_ua = None
        if user_agent is not None:
            if not isinstance(user_agent, str):
                raise ValueError('User-Agent 必须为字符串')
            cleaned_ua = user_agent.strip()[:MAX_USER_AGENT_LENGTH] or None
        cleaned_proxy = validate_proxy_url(proxy_url)
        cleaned_note = (note or '').strip()[:MAX_NOTE_LENGTH] if isinstance(note, str) else ''

        fp = cookie_fingerprint(normalized)
        with self._lock:
            for existing in self._entries:
                if cookie_fingerprint(existing.cookie) == fp:
                    raise ValueError(f'该 Cookie 已存在于池中（{existing.label}）')
            entry_id = f'ck_{secrets.token_hex(6)}'
            cleaned_label = (label or '').strip()[:MAX_LABEL_LENGTH] if isinstance(label, str) else ''
            if not cleaned_label:
                cleaned_label = f'Cookie #{len(self._entries) + 1}'
            now_s = _now_str()
            entry = CookieEntry(
                id=entry_id,
                label=cleaned_label,
                cookie=normalized,
                enabled=enabled,
                weight=weight,
                user_agent=cleaned_ua,
                proxy_url=cleaned_proxy,
                note=cleaned_note,
                created_at=now_s,
                updated_at=now_s,
            )
            self._entries.append(entry)
            persisted, persist_error = self._persist_locked()
            return entry, persisted, persist_error

    def update_entry(
        self,
        cookie_id: str,
        *,
        label: object = ...,
        cookie: object = ...,
        enabled: object = ...,
        weight: object = ...,
        user_agent: object = ...,
        proxy_url: object = ...,
        note: object = ...,
        clear_cooldown: bool = False,
    ) -> tuple[Optional[CookieEntry], bool, Optional[str], bool]:
        """更新指定条目；返回 (entry, persisted, persist_error, cookie_changed)。"""
        with self._lock:
            entry = self._find_locked(cookie_id)
            if entry is None:
                return None, True, None, False

            cookie_changed = False
            if cookie is not ...:
                if not isinstance(cookie, str):
                    raise ValueError('cookie 必须为字符串')
                normalized = normalize_cookie(cookie)
                if not normalized:
                    raise ValueError('Cookie 不能为空')
                if len(normalized) > MAX_COOKIE_LENGTH:
                    raise ValueError('Cookie 过长')
                fp = cookie_fingerprint(normalized)
                for other in self._entries:
                    if other.id != cookie_id and cookie_fingerprint(other.cookie) == fp:
                        raise ValueError(f'该 Cookie 已存在于池中（{other.label}）')
                if normalized != entry.cookie:
                    entry.cookie = normalized
                    entry.status = 'unknown'
                    entry.account_id = None
                    entry.fail_count = 0
                    entry.last_error = None
                    entry.cooldown_until = None
                    cookie_changed = True

            if label is not ...:
                if not isinstance(label, str) or not label.strip():
                    raise ValueError('名称不能为空')
                entry.label = label.strip()[:MAX_LABEL_LENGTH]
            if enabled is not ...:
                if not isinstance(enabled, bool):
                    raise ValueError('enabled 必须为布尔值')
                entry.enabled = enabled
            if weight is not ...:
                if isinstance(weight, bool) or not isinstance(weight, int) or not 1 <= weight <= 100:
                    raise ValueError('权重必须为 1-100 的整数')
                entry.weight = weight
            if user_agent is not ...:
                if user_agent is not None and not isinstance(user_agent, str):
                    raise ValueError('User-Agent 必须为字符串')
                entry.user_agent = (user_agent.strip()[:MAX_USER_AGENT_LENGTH] or None) if user_agent else None
            if proxy_url is not ...:
                entry.proxy_url = validate_proxy_url(proxy_url)
            if note is not ...:
                if note is not None and not isinstance(note, str):
                    raise ValueError('备注必须为字符串')
                entry.note = (note or '').strip()[:MAX_NOTE_LENGTH]
            if clear_cooldown:
                entry.cooldown_until = None

            entry.updated_at = _now_str()
            persisted, persist_error = self._persist_locked()
            return entry, persisted, persist_error, cookie_changed

    def delete_entry(self, cookie_id: str) -> tuple[Optional[CookieEntry], List[str], bool, Optional[str]]:
        with self._lock:
            entry = self._find_locked(cookie_id)
            if entry is None:
                return None, [], True, None
            self._entries = [item for item in self._entries if item.id != cookie_id]
            affected_rooms = [live_id for live_id, cid in list(self._room_bindings.items()) if cid == cookie_id]
            for live_id in affected_rooms:
                self._room_bindings.pop(live_id, None)
            persisted, persist_error = self._persist_locked()
            return entry, sorted(affected_rooms), persisted, persist_error

    def clear_entries(self) -> tuple[int, bool, Optional[str]]:
        with self._lock:
            removed = len(self._entries)
            self._entries.clear()
            self._room_bindings.clear()
            persisted, persist_error = self._persist_locked()
            return removed, persisted, persist_error

    def sync_legacy_cookie(self, cookie: str) -> tuple[bool, Optional[str]]:
        """与传统单 Cookie 接口同步：清空时清空池；非空时更新首位或新增默认条目。"""
        normalized = normalize_cookie(cookie or '')
        with self._lock:
            if not normalized:
                self._entries.clear()
                self._room_bindings.clear()
                return self._persist_locked()

            fp = cookie_fingerprint(normalized)
            for existing in self._entries:
                if cookie_fingerprint(existing.cookie) == fp:
                    existing.enabled = True
                    existing.cooldown_until = None
                    existing.updated_at = _now_str()
                    return self._persist_locked()

            if self._entries:
                primary = self._entries[0]
                primary.cookie = normalized
                primary.enabled = True
                primary.status = 'unknown'
                primary.account_id = None
                primary.fail_count = 0
                primary.last_error = None
                primary.cooldown_until = None
                primary.updated_at = _now_str()
            else:
                self._entries.append(CookieEntry(
                    id=f'ck_{secrets.token_hex(6)}',
                    label='默认 Cookie',
                    cookie=normalized,
                    enabled=True,
                ))
            return self._persist_locked()

    def update_settings(
        self,
        *,
        strategy: object = ...,
        auto_failover: object = ...,
        cooldown_seconds: object = ...,
    ) -> tuple[dict, bool, Optional[str]]:
        with self._lock:
            if strategy is not ...:
                if not isinstance(strategy, str) or strategy not in SELECTION_STRATEGIES:
                    valid = ', '.join(SELECTION_STRATEGIES.keys())
                    raise ValueError(f'不支持的轮询策略，可选值: {valid}')
                self.strategy = strategy
            if auto_failover is not ...:
                if not isinstance(auto_failover, bool):
                    raise ValueError('auto_failover 必须为布尔值')
                self.auto_failover = auto_failover
            if cooldown_seconds is not ...:
                if isinstance(cooldown_seconds, bool) or not isinstance(cooldown_seconds, int):
                    raise ValueError('cooldown_seconds 必须为整数')
                if not 0 <= cooldown_seconds <= MAX_COOLDOWN_SECONDS:
                    raise ValueError(f'cooldown_seconds 必须在 0-{MAX_COOLDOWN_SECONDS} 之间')
                self.cooldown_seconds = cooldown_seconds
            persisted, persist_error = self._persist_locked()
            return self.summary(), persisted, persist_error

    # -------- 单条目 / 全池测活 --------

    def probe_entry(
        self,
        cookie_id: str,
        *,
        trigger: str = 'manual',
        skip_debounce: bool = False,
    ) -> Optional[dict]:
        """对单个条目发起主动测活；网络 I/O 期间不持有状态锁。"""
        with self._probe_lock:
            return self._probe_entry_locked_probe(cookie_id, trigger=trigger, skip_debounce=skip_debounce)

    def _probe_entry_locked_probe(
        self,
        cookie_id: str,
        *,
        trigger: str,
        skip_debounce: bool,
    ) -> Optional[dict]:
        with self._lock:
            entry = self._find_locked(cookie_id)
            if entry is None:
                return None
            cookie_snapshot = entry.cookie
            user_agent = entry.user_agent
            proxy_url = entry.proxy_url

        proxies = proxy_url_to_requests_proxies(proxy_url)
        result = cookie_health.probe_douyin_cookie(cookie_snapshot, proxies=proxies, user_agent=user_agent)
        now_s = _now_str()

        with self._lock:
            entry = self._find_locked(cookie_id)
            if entry is None or entry.cookie != cookie_snapshot:
                return None
            old_status = entry.status
            entry.last_check_time = now_s
            entry.last_trigger = trigger
            if result.outcome == 'alive':
                entry.fail_count = 0
                entry.last_error = None
                entry.last_ok_time = now_s
                entry.status = 'healthy'
                entry.cooldown_until = None
                parsed_uid = _extract_account_id(result)
                if parsed_uid and parsed_uid != entry.account_id:
                    entry.account_id = parsed_uid
                    self._persist_locked()
            elif result.outcome == 'dead':
                entry.fail_count += 1
                entry.last_error = result.detail
                if skip_debounce or entry.fail_count >= 2:
                    entry.status = 'dead'
                else:
                    entry.status = 'suspect'
            else:
                entry.last_error = result.detail

            logger.info(
                f'Cookie 池探测完成: id={entry.id}, label={entry.label}, '
                f'trigger={trigger}, outcome={result.outcome}, status={entry.status}, detail={result.detail}'
            )
            by_cookie = self._rooms_by_cookie_locked()
            return {
                'entry': entry.to_public_dict(bound_rooms=by_cookie.get(entry.id, [])),
                'outcome': result.outcome,
                'detail': result.detail,
                'transitioned_to_dead': old_status != 'dead' and entry.status == 'dead',
                'transitioned_to_healthy': old_status == 'dead' and entry.status == 'healthy',
            }

    def probe_all(self, *, trigger: str = 'scheduled', skip_debounce: bool = False) -> dict:
        """串行探测池中所有已启用条目，返回汇总结果与状态跃迁列表。"""
        with self._probe_lock:
            with self._lock:
                target_ids = [entry.id for entry in self._entries if entry.enabled and entry.cookie]
            results = []
            newly_dead_ids = []
            newly_recovered_ids = []
            for cookie_id in target_ids:
                item = self._probe_entry_locked_probe(
                    cookie_id,
                    trigger=trigger,
                    skip_debounce=skip_debounce,
                )
                if item is None:
                    continue
                results.append(item)
                if item['transitioned_to_dead']:
                    newly_dead_ids.append(cookie_id)
                elif item['transitioned_to_healthy']:
                    newly_recovered_ids.append(cookie_id)
            return {
                'results': results,
                'newly_dead_ids': newly_dead_ids,
                'newly_recovered_ids': newly_recovered_ids,
                'summary': self.summary(),
            }
