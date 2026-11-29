"""L1 API 集成测试：多 Cookie 池 CRUD、策略配置、单条/全池测活与房间轮换。"""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from services.cookie_health import CookieProbeResult
from services.cookie_pool import CookiePoolService, JsonFileCookiePoolStore

pytestmark = pytest.mark.integration


@pytest.fixture
def isolated_pool(monkeypatch, tmp_path):
    """每个测试隔离独立的 CookiePoolService + 临时持久化文件，避免污染生产数据或相互影响。"""
    import app as app_module
    import config

    original_cookie = config.DOUYIN_COOKIE
    original_pool = app_module.cookie_pool_service
    store = JsonFileCookiePoolStore(tmp_path / 'cookie_pool.json')
    pool = CookiePoolService(store=store, strategy='round_robin', auto_failover=True)

    monkeypatch.setattr(app_module, 'cookie_pool_service', pool)
    monkeypatch.setattr(app_module.room_manager, 'cookie_pool', pool)
    monkeypatch.setattr(app_module.cookie_health_service, 'cookie_pool', pool)
    monkeypatch.setattr(app_module, 'update_env_value', lambda key, value: None)
    monkeypatch.setattr(config, 'DOUYIN_COOKIE', '')

    app_module.cookie_health_service.status = 'unconfigured'
    app_module.cookie_health_service.fail_count = 0
    app_module.cookie_health_service.last_check_time = None
    app_module.cookie_health_service.last_ok_time = None
    app_module.cookie_health_service.last_error = None
    app_module.cookie_health_service.last_trigger = None
    app_module.cookie_health_service._last_probe_at = None

    yield pool, app_module
    config.DOUYIN_COOKIE = original_cookie
    app_module.cookie_pool_service = original_pool


def test_cookie_pool_crud_and_masking_lifecycle(api_client, isolated_pool, monkeypatch):
    pool, _ = isolated_pool

    def fake_probe(cookie, proxies=None, user_agent=None):
        if 'good_a' in cookie:
            return CookieProbeResult('alive', '登录用户 id=10001', account_id='10001')
        return CookieProbeResult('dead', '未检测到登录态 (status_code=20003)')

    monkeypatch.setattr('services.cookie_health.probe_douyin_cookie', fake_probe)

    # 1. 初始为空
    r0 = api_client.get('/api/cookie-pool')
    assert r0.status == 200
    assert r0.json()['total_count'] == 0
    assert len(r0.json()['available_strategies']) >= 3

    # 2. 添加第一个有效 Cookie（自动测活）
    secret_a = 'sessionid=good_a_secret_987654; ttwid=abc123'
    r1 = api_client.post('/api/cookie-pool/entries', data={
        'label': '主账号',
        'cookie': secret_a,
        'user_agent': 'Mozilla/5.0 TestUA',
        'proxy_url': 'http://127.0.0.1:7890',
        'note': '主力号',
        'probe_now': True,
    })
    assert r1.status == 201
    assert 'good_a_secret_987654' not in r1.text()
    body1 = r1.json()
    assert body1['success'] is True
    assert body1['entry']['status'] == 'healthy'
    assert body1['entry']['account_id'] == '10001'
    assert body1['health']['status'] == 'healthy'
    entry_a_id = body1['entry']['id']

    # 3. 重复添加同一个 Cookie 应返回 400
    dup = api_client.post('/api/cookie-pool/entries', data={'cookie': secret_a})
    assert dup.status == 400

    # 4. 添加第二个失效 Cookie
    r2 = api_client.post('/api/cookie-pool/entries', data={
        'label': '备用号',
        'cookie': 'sessionid=bad_b_secret_123456',
        'probe_now': True,
    })
    assert r2.status == 201
    entry_b_id = r2.json()['entry']['id']
    assert r2.json()['entry']['status'] == 'dead'
    # 只要还有 1 个健康 Cookie，全局健康仍保持 healthy
    assert r2.json()['health']['status'] == 'healthy'
    assert r2.json()['pool']['healthy_count'] == 1
    assert r2.json()['pool']['dead_count'] == 1

    # 5. 更新策略配置
    r_cfg = api_client.put('/api/cookie-pool/settings', data={
        'strategy': 'least_loaded',
        'auto_failover': True,
        'cooldown_seconds': 600,
    })
    assert r_cfg.status == 200
    assert r_cfg.json()['pool']['strategy'] == 'least_loaded'
    assert r_cfg.json()['pool']['cooldown_seconds'] == 600

    # 6. 停用条目并重新验证
    r_upd = api_client.put(f'/api/cookie-pool/entries/{entry_b_id}', data={
        'enabled': False,
        'label': '备用号(暂停)',
        'probe_now': False,
    })
    assert r_upd.status == 200
    assert r_upd.json()['entry']['enabled'] is False
    assert r_upd.json()['entry']['label'] == '备用号(暂停)'

    # 7. 单条测活与全池测活
    r_chk_one = api_client.post(f'/api/cookie-pool/entries/{entry_a_id}/check')
    assert r_chk_one.status == 200
    assert r_chk_one.json()['entry']['status'] == 'healthy'

    r_chk_all = api_client.post('/api/cookie-pool/check')
    assert r_chk_all.status == 200
    assert r_chk_all.json()['pool']['healthy_count'] == 1

    # 8. 旧 GET /api/douyin-cookie 兼容返回 pool 摘要
    r_legacy = api_client.get('/api/douyin-cookie')
    assert r_legacy.status == 200
    assert r_legacy.json()['configured'] is True
    assert r_legacy.json()['pool']['strategy'] == 'least_loaded'

    # 9. 删除条目
    r_del = api_client.delete(f'/api/cookie-pool/entries/{entry_b_id}')
    assert r_del.status == 200
    assert r_del.json()['pool']['total_count'] == 1

    # 不存在条目返回 404
    assert api_client.delete('/api/cookie-pool/entries/ck_missing').status == 404


def test_cookie_pool_rotate_endpoint_and_validation(api_client, isolated_pool, monkeypatch):
    pool, app_module = isolated_pool
    # 空池调用轮换应返回 400
    assert api_client.post('/api/cookie-pool/rotate', data={}).status == 400

    e1, _, _ = pool.add_entry('sessionid=rot_aaa_11111111', label='号1')
    e2, _, _ = pool.add_entry('sessionid=rot_bbb_22222222', label='号2')
    rotate_mock = Mock(return_value=2)
    monkeypatch.setattr(app_module.room_manager, 'rotate_cookie_for_rooms', rotate_mock)

    resp = api_client.post('/api/cookie-pool/rotate', data={'reconnect_active': True})
    assert resp.status == 200
    assert resp.json()['rotated_rooms'] == 2
    rotate_mock.assert_called_once_with(reconnect_active=True)

    # 非法策略返回 400
    bad_strategy = api_client.put('/api/cookie-pool/settings', data={'strategy': 'nonexistent'})
    assert bad_strategy.status == 400

    # 非法代理地址返回 400
    bad_proxy = api_client.post('/api/cookie-pool/entries', data={
        'cookie': 'sessionid=rot_ccc_33333333',
        'proxy_url': 'ftp://127.0.0.1:21',
    })
    assert bad_proxy.status == 400
