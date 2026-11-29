"""多 Cookie 池与轮询框架单元测试：策略分发、持久化、脱敏、测活与自动故障切换。"""
import stat
import threading
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import config
from services.cookie_health import CookieHealthService, CookieProbeResult
from services.cookie_pool import (
    CookiePoolService,
    CookieSelectionStrategy,
    JsonFileCookiePoolStore,
    SELECTION_STRATEGIES,
    mask_cookie_summary,
    register_strategy,
    validate_proxy_url,
)
from services.room_manager import MonitoredRoom, RoomManager


class _StubDataService:
    def __init__(self):
        self.events = []
        self.reconnects = []

    def log_system_event(self, live_id, event_type, message=None, data=None, anchor_name=None):
        self.events.append((live_id, event_type, message))

    def list_live_rooms(self, status=None):
        return []

    def cleanup_stale_live_sessions(self, stale_threshold_hours=24):
        return 0

    def update_live_room_reconnect(self, live_id, count):
        self.reconnects.append((live_id, count))


def _make_pool_with_three(strategy='round_robin'):
    pool = CookiePoolService(store=None, strategy=strategy)
    e1, _, _ = pool.add_entry('sessionid=aaaa1111bbbb2222', label='小号A')
    e2, _, _ = pool.add_entry('sessionid=cccc3333dddd4444', label='小号B')
    e3, _, _ = pool.add_entry('sessionid=eeee5555ffff6666', label='小号C')
    return pool, [e1, e2, e3]


# ==================== 1. 轮询策略测试 ====================

def test_round_robin_cycles_through_eligible_cookies():
    pool, entries = _make_pool_with_three('round_robin')
    picked = [pool.acquire(purpose='status_poll').cookie_id for _ in range(6)]
    ids = [e.id for e in entries]
    assert picked == ids + ids


def test_least_loaded_prefers_cookie_with_fewest_bound_rooms():
    pool, entries = _make_pool_with_three('least_loaded')
    l1 = pool.acquire(purpose='room_connect', live_id='room_1')
    l2 = pool.acquire(purpose='room_connect', live_id='room_2')
    l3 = pool.acquire(purpose='room_connect', live_id='room_3')
    assert {l1.cookie_id, l2.cookie_id, l3.cookie_id} == {e.id for e in entries}

    # 释放 room_2 后，下一次连接应优先分配给刚空出来的那个 Cookie
    freed_id = l2.cookie_id
    pool.release_room('room_2')
    l4 = pool.acquire(purpose='room_connect', live_id='room_4')
    assert l4.cookie_id == freed_id
    assert pool.get_room_binding('room_4') == freed_id


def test_failover_sticks_to_primary_until_dead_or_cooling_or_disabled():
    pool, [e1, e2, e3] = _make_pool_with_three('failover')
    assert pool.acquire(purpose='status_poll').cookie_id == e1.id
    assert pool.acquire(purpose='status_poll').cookie_id == e1.id

    # 主 Cookie 冷却 → 自动顺延到 e2
    pool.mark_cooldown(e1.id, seconds=120, reason='风控冷却')
    assert pool.acquire(purpose='status_poll').cookie_id == e2.id

    # e2 停用 → 自动顺延到 e3
    pool.update_entry(e2.id, enabled=False)
    assert pool.acquire(purpose='status_poll').cookie_id == e3.id

    # 清除 e1 冷却 → 回到主 Cookie e1
    pool.clear_cooldown(e1.id)
    assert pool.acquire(purpose='status_poll').cookie_id == e1.id


def test_skips_dead_and_prefers_non_suspect_cookies():
    pool, [e1, e2, e3] = _make_pool_with_three('round_robin')
    e1.status = 'dead'
    e2.status = 'suspect'
    e3.status = 'healthy'

    # 优先选 healthy/unknown，跳过 dead 和 suspect
    assert [pool.acquire().cookie_id for _ in range(3)] == [e3.id, e3.id, e3.id]

    # 当唯一非 suspect 也失活时，降级到 suspect
    e3.status = 'dead'
    assert pool.acquire().cookie_id == e2.id

    # 全部 dead 时返回 None
    e2.status = 'dead'
    assert pool.acquire() is None


def test_custom_strategy_registration_extension_point():
    class ReverseLastStrategy(CookieSelectionStrategy):
        name = 'test_reverse_last'
        label = '末尾优先'
        description = '测试自定义策略扩展'

        def select(self, candidates, context):
            return candidates[-1] if candidates else None

    register_strategy(ReverseLastStrategy())
    try:
        pool, [_, _, e3] = _make_pool_with_three('test_reverse_last')
        assert pool.acquire().cookie_id == e3.id
    finally:
        SELECTION_STRATEGIES.pop('test_reverse_last', None)


# ==================== 2. 持久化、脱敏与校验测试 ====================

def test_json_store_atomic_persistence_and_0600_mode(tmp_path):
    store_path = tmp_path / 'cookie_pool.json'
    store = JsonFileCookiePoolStore(store_path)
    pool = CookiePoolService(store=store, strategy='least_loaded', auto_failover=False, cooldown_seconds=180)
    entry, persisted, err = pool.add_entry(
        'Cookie: sessionid=secret1234567890\nttwid=xyz',
        label='主账号',
        user_agent='CustomUA/1.0',
        proxy_url='http://127.0.0.1:7890',
        note='测试备注',
    )
    assert persisted is True
    assert err is None
    assert stat.S_IMODE(store_path.stat().st_mode) == 0o600

    # 重建实例应完整还原策略、配置和条目
    reloaded = CookiePoolService(store=JsonFileCookiePoolStore(store_path))
    assert reloaded.strategy == 'least_loaded'
    assert reloaded.auto_failover is False
    assert reloaded.cooldown_seconds == 180
    loaded_entry = reloaded.get_entry(entry.id)
    assert loaded_entry is not None
    assert loaded_entry.label == '主账号'
    assert loaded_entry.cookie == 'sessionid=secret1234567890 ttwid=xyz'
    assert loaded_entry.user_agent == 'CustomUA/1.0'
    assert loaded_entry.proxy_url == 'http://127.0.0.1:7890'
    assert loaded_entry.note == '测试备注'

    # 公开字典不得泄露明文
    public_text = str(reloaded.summary())
    assert 'secret1234567890' not in public_text
    assert 'sessionid=secr****7890' in mask_cookie_summary('sessionid=secret1234567890; ttwid=abc')


def test_seed_from_env_cookie_when_store_absent(tmp_path):
    store = JsonFileCookiePoolStore(tmp_path / 'cookie_pool.json')
    pool = CookiePoolService(store=store, initial_cookie='sessionid=fromenv123456')
    assert pool.has_entries() is True
    assert pool.primary_cookie() == 'sessionid=fromenv123456'
    assert pool.list_entries()[0]['label'] == '默认 Cookie'


def test_duplicate_cookie_and_invalid_proxy_rejected():
    pool = CookiePoolService(store=None)
    pool.add_entry('sessionid=dup123456789', label='A')
    with pytest.raises(ValueError, match='已存在'):
        pool.add_entry('Cookie: sessionid=dup123456789', label='B')

    assert validate_proxy_url('socks5://127.0.0.1:1080') == 'socks5://127.0.0.1:1080'
    for bad in ('ftp://127.0.0.1:7890', 'http://user:pass@127.0.0.1:7890', 'http://127.0.0.1:99999', 'not-a-url'):
        with pytest.raises(ValueError):
            validate_proxy_url(bad)


def test_empty_pool_falls_back_to_config_cookie(monkeypatch):
    monkeypatch.setattr(config, 'DOUYIN_COOKIE', 'sessionid=legacyfallback')
    pool = CookiePoolService(store=None)
    lease = pool.acquire(purpose='status_poll')
    assert lease is not None
    assert lease.cookie_id is None
    assert lease.cookie == 'sessionid=legacyfallback'


# ==================== 3. 测活与自动故障切换测试 ====================

def test_pool_probe_extracts_account_id_and_auto_failover_rotates_room(monkeypatch):
    data_service = _StubDataService()
    pool = CookiePoolService(store=None, strategy='failover', auto_failover=True)
    e1, _, _ = pool.add_entry('sessionid=primary_dead_1111', label='主号')
    e2, _, _ = pool.add_entry('sessionid=backup_alive_2222', label='备用号')

    manager = RoomManager(data_service, socketio=None, cookie_pool=pool)
    room = MonitoredRoom('room_100', manager)
    room.cookie_id = e1.id
    pool.bind_room('room_100', e1.id)
    room.thread = SimpleNamespace(is_alive=lambda: True)
    room.fetcher = SimpleNamespace(
        update_douyin_cookie=Mock(),
        _fetcher=SimpleNamespace(ws=SimpleNamespace(keep_running=True)),
    )
    manager.active_rooms['room_100'] = room

    health = CookieHealthService(manager, data_service, cookie_pool=pool)

    def fake_probe(cookie, proxies=None, user_agent=None):
        if 'primary_dead' in cookie:
            return CookieProbeResult('dead', '未检测到登录态 (status_code=20003)')
        return CookieProbeResult('alive', '登录用户 id=99887766', account_id='99887766')

    monkeypatch.setattr('services.cookie_health.probe_douyin_cookie', fake_probe)

    # 跳过防抖全池测活：主号 dead，备用号 alive → room_100 自动切到备用号
    snap = health.run_probe(trigger='manual', skip_debounce=True)
    assert snap['status'] == 'healthy'
    assert snap['pool']['healthy_count'] == 1
    assert snap['pool']['dead_count'] == 1
    assert pool.get_entry(e2.id).account_id == '99887766'
    assert room.cookie_id == e2.id
    assert pool.get_room_binding('room_100') == e2.id
    room.fetcher.update_douyin_cookie.assert_called_once_with(
        'sessionid=backup_alive_2222',
        reconnect=True,
        cookie_id=e2.id,
    )
    assert any(ev[1] == 'cookie_failover' for ev in data_service.events)


def test_room_manager_rotate_rebalances_rooms_across_pool():
    data_service = _StubDataService()
    pool, [e1, e2, e3] = _make_pool_with_three('least_loaded')
    manager = RoomManager(data_service, socketio=None, cookie_pool=pool)

    for live_id in ('r1', 'r2', 'r3'):
        room = MonitoredRoom(live_id, manager)
        room.cookie_id = e1.id
        pool.bind_room(live_id, e1.id)
        room.thread = SimpleNamespace(is_alive=lambda: False)
        room.fetcher = SimpleNamespace(update_douyin_cookie=Mock(), _fetcher=SimpleNamespace(ws=None))
        manager.active_rooms[live_id] = room

    rotated = manager.rotate_cookie_for_rooms(reconnect_active=True)
    assert rotated == 2  # r1 保持 e1，r2/r3 分摊到 e2/e3
    assigned = {manager.active_rooms[r].cookie_id for r in ('r1', 'r2', 'r3')}
    assert assigned == {e1.id, e2.id, e3.id}


def test_monitored_room_create_temp_fetcher_rotates_cookie_pool(monkeypatch):
    data_service = _StubDataService()
    pool, [e1, e2, _] = _make_pool_with_three('round_robin')
    pool.update_entry(e1.id, user_agent='UA-One', proxy_url='http://127.0.0.1:7890')
    manager = RoomManager(data_service, socketio=None, cookie_pool=pool)
    room = MonitoredRoom('poll_room', manager)

    captured = []

    class FakeFetcher:
        def __init__(self, live_id, **kwargs):
            captured.append((live_id, kwargs))

    monkeypatch.setattr('crawler.DouyinLiveWebFetcher', FakeFetcher)
    room._create_temp_fetcher('status_poll')
    room._create_temp_fetcher('status_poll')

    assert len(captured) == 2
    assert captured[0][1]['douyin_cookie'] == e1.cookie
    assert captured[0][1]['user_agent'] == 'UA-One'
    assert captured[0][1]['proxy_url'] == 'http://127.0.0.1:7890'
    assert captured[1][1]['douyin_cookie'] == e2.cookie
