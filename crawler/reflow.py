from dataclasses import dataclass
import re
import threading
import time
from typing import Optional

import requests

import config


REFLOW_INFO_URL = 'https://webcast.amemv.com/webcast/room/reflow/info/'
REFLOW_TIMEOUT = (2, 3)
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
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return str(value) if value > 0 else None
    if isinstance(value, str) and _ROOM_ID_RE.fullmatch(value):
        return value
    return None


class RoomIdCache:
    """One monitor's last page or enter ID. Reflow hits never renew it."""

    __slots__ = ('_room_id', '_updated_at', '_lock')

    def __init__(self):
        self._room_id: str | None = None
        self._updated_at = 0.0
        self._lock = threading.Lock()

    def get(self) -> str | None:
        with self._lock:
            age = time.monotonic() - self._updated_at
            if not config.MONITOR_REFLOW_ENABLED or not 0 <= age < config.MONITOR_REFLOW_CACHE_TTL:
                self._room_id = None
            return self._room_id

    def set(self, room_id: str) -> None:
        with self._lock:
            if config.MONITOR_REFLOW_ENABLED and config.MONITOR_REFLOW_CACHE_TTL > 0:
                self._room_id = normalize_room_id(room_id)
                self._updated_at = time.monotonic()
            else:
                self._room_id = None

    def clear(self) -> None:
        with self._lock:
            self._room_id = None


def _has_business_error(mapping: dict) -> bool:
    for key in _BUSINESS_ERROR_KEYS:
        if key in mapping and mapping[key] is not None:
            value = mapping[key]
            if not _is_strict_int(value) or value != 0:
                return True
    prompts = mapping.get('prompts')
    return isinstance(prompts, str) and bool(prompts.strip())


def parse_reflow_response(payload, expected_room_id: str) -> Optional[ReflowHit]:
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

    detected_at = time.time()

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
) -> Optional[ReflowHit]:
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
    with requests.get(
        REFLOW_INFO_URL,
        params=params,
        headers={'User-Agent': ua},
        proxies=proxies,
        timeout=REFLOW_TIMEOUT,
        allow_redirects=False,
    ) as response:
        if response.status_code != 200:
            return None
        try:
            payload = response.json()
        except ValueError:
            return None
        return parse_reflow_response(payload, normalized)
