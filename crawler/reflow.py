"""Reflow opening probe and per-room session ID cache."""
from dataclasses import dataclass
import math
import re
import threading
import time
from typing import Optional

import requests

import config


REFLOW_INFO_URL = 'https://webcast.amemv.com/webcast/room/reflow/info/'
REFLOW_TIMEOUT = (2, 3)
DEFAULT_REFLOW_CACHE_TTL = 300
DEFAULT_REFLOW_USER_AGENT = 'Mozilla/5.0'

_ROOM_ID_RE = re.compile(r'[1-9][0-9]*')
_BUSINESS_ERROR_KEYS = ('status_code', 'errno', 'code', 'error_code')


@dataclass(frozen=True)
class ReflowHit:
    room_id: str
    detected_at: float
    platform_start_at: Optional[int] = None
    anchor_name: Optional[str] = None
    anchor_id: Optional[str] = None


def _is_strict_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def normalize_room_id(value) -> Optional[str]:
    """Return canonical positive numeric room_id string, or None if invalid."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return str(value) if value > 0 else None
    if isinstance(value, str) and _ROOM_ID_RE.fullmatch(value):
        return value
    return None


def is_reflow_enabled() -> bool:
    return bool(getattr(config, 'MONITOR_REFLOW_ENABLED', False))


def _coerce_ttl(raw, default: float) -> float:
    if isinstance(raw, bool):
        return default
    try:
        ttl = float(raw)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(ttl):
        return default
    return max(0.0, ttl)


def default_reflow_cache_ttl() -> float:
    raw = getattr(config, 'MONITOR_REFLOW_CACHE_TTL', DEFAULT_REFLOW_CACHE_TTL)
    return _coerce_ttl(raw, float(DEFAULT_REFLOW_CACHE_TTL))


class RoomIdCache:
    """In-memory per-room cache storing only one validated numeric room_id and monotonic TTL."""

    __slots__ = ('_ttl', '_room_id', '_updated_at', '_entry_ttl', '_lock')

    def __init__(self, ttl: Optional[float] = None):
        self._ttl = ttl
        self._room_id: Optional[str] = None
        self._updated_at: Optional[float] = None
        self._entry_ttl: Optional[float] = None
        self._lock = threading.Lock()

    def _effective_ttl(self, ttl: Optional[float] = None) -> float:
        if ttl is not None:
            return _coerce_ttl(ttl, 0.0)
        if self._ttl is not None:
            return _coerce_ttl(self._ttl, 0.0)
        return default_reflow_cache_ttl()

    def get(self, now: Optional[float] = None) -> Optional[str]:
        current = time.monotonic() if now is None else float(now)
        with self._lock:
            if self._room_id is None or self._updated_at is None:
                return None
            ttl = self._effective_ttl(self._entry_ttl)
            if ttl <= 0.0 or current < self._updated_at or (current - self._updated_at) >= ttl:
                self._room_id = None
                self._updated_at = None
                self._entry_ttl = None
                return None
            return self._room_id

    def set(self, room_id, *, ttl: Optional[float] = None, now: Optional[float] = None) -> bool:
        normalized = normalize_room_id(room_id)
        if normalized is None:
            return False
        effective_ttl = self._effective_ttl(ttl)
        current = time.monotonic() if now is None else float(now)
        with self._lock:
            if effective_ttl <= 0.0:
                self._room_id = None
                self._updated_at = None
                self._entry_ttl = None
                return False
            self._room_id = normalized
            self._updated_at = current
            self._entry_ttl = ttl
            return True

    def clear(self) -> None:
        with self._lock:
            self._room_id = None
            self._updated_at = None
            self._entry_ttl = None


def _has_business_error(mapping: dict) -> bool:
    for key in _BUSINESS_ERROR_KEYS:
        if key in mapping and mapping[key] is not None:
            value = mapping[key]
            if not _is_strict_int(value) or value != 0:
                return True
    prompts = mapping.get('prompts')
    return isinstance(prompts, str) and bool(prompts.strip())


def parse_reflow_response(payload, expected_room_id, now: Optional[float] = None) -> Optional[ReflowHit]:
    """Validate Reflow JSON payload strictly; return ReflowHit only on confirmed live match."""
    expected = normalize_room_id(expected_room_id)
    if expected is None or not isinstance(payload, dict):
        return None
    if _has_business_error(payload):
        return None

    data = payload.get('data')
    if not isinstance(data, dict) or _has_business_error(data):
        return None

    room = data.get('room')
    if not isinstance(room, dict):
        return None

    status = room.get('status')
    if not _is_strict_int(status) or status != 2:
        return None

    present_ids = [
        room[key] for key in ('id_str', 'id')
        if key in room and room[key] is not None and room[key] != ''
    ]
    if not present_ids:
        return None
    if any(normalize_room_id(raw_id) != expected for raw_id in present_ids):
        return None

    detected_at = time.time() if now is None else float(now)

    platform_start_at = None
    raw_start = room.get('start_time')
    if _is_strict_int(raw_start) and 1_000_000_000 <= raw_start <= detected_at:
        platform_start_at = raw_start

    anchor_name = None
    anchor_id = None
    owner = room.get('owner')
    if isinstance(owner, dict):
        nickname = owner.get('nickname')
        if isinstance(nickname, str) and nickname:
            anchor_name = nickname
        raw_owner_id = owner.get('id_str')
        if raw_owner_id is None or raw_owner_id == '':
            raw_owner_id = owner.get('id')
        if isinstance(raw_owner_id, str) and raw_owner_id:
            anchor_id = raw_owner_id
        elif _is_strict_int(raw_owner_id) and raw_owner_id > 0:
            anchor_id = str(raw_owner_id)

    return ReflowHit(
        room_id=expected,
        detected_at=detected_at,
        platform_start_at=platform_start_at,
        anchor_name=anchor_name,
        anchor_id=anchor_id,
    )


def probe_reflow(
    room_id: str,
    *,
    user_agent: Optional[str] = None,
    proxies: Optional[dict] = None,
    timeout=REFLOW_TIMEOUT,
) -> Optional[ReflowHit]:
    """Send an unauthenticated Reflow info probe for a cached numeric room_id."""
    normalized = normalize_room_id(room_id)
    if normalized is None:
        return None

    ua = user_agent.strip() if isinstance(user_agent, str) and user_agent.strip() else DEFAULT_REFLOW_USER_AGENT
    params = {
        'type_id': '0',
        'live_id': '1',
        'version_code': '99.9.9',
        'app_id': '1128',
        'room_id': normalized,
        'room_id_str': normalized,
    }
    response = requests.get(
        REFLOW_INFO_URL,
        params=params,
        headers={'User-Agent': ua},
        proxies=proxies,
        timeout=timeout,
        allow_redirects=False,
    )
    try:
        status_code = getattr(response, 'status_code', None)
        if not _is_strict_int(status_code) or status_code != 200:
            return None
        try:
            payload = response.json()
        except (ValueError, TypeError):
            return None
        return parse_reflow_response(payload, normalized)
    finally:
        close = getattr(response, 'close', None)
        if callable(close):
            close()
