from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

import config
from models.database import CHINA_TZ, UserAvatarHistory, get_china_now
from protobuf import douyin as protocol
from services import room_manager as room_manager_module
from services.avatar_history import (
    AvatarHistoryService,
    FETCH_STATUS_CACHED,
    FETCH_STATUS_FAILED,
    extract_avatar_from_proto,
    is_trackable_user_id,
    normalize_avatar_key,
    resolve_avatar_url,
)
from services.data_service import DataService
from ws_handlers.handlers import WebDouyinLiveFetcher


VALID_JPEG = b'\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9'
VALID_PNG = b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01'
VALID_WEBP = b'RIFF\x18\x00\x00\x00WEBPVP8 \x0c\x00\x00\x00\x00\x00\x00\x00'
VALID_GIF = b'GIF89a\x01\x00\x01\x00\x00\x00\x00;'


@pytest.fixture
def svc(tmp_path):
    service = DataService(f'sqlite:///{tmp_path / "avatar_history_test.db"}')
    service.create_tables()
    try:
        yield service
    finally:
        service.drop_tables()
        service.close_session()


def test_normalize_avatar_key_dedupes_cdn_hosts_queries_and_sizes():
    url_a = (
        'https://p3-webcast.douyinpic.com/img/aweme/100x100/aweme-avatar/'
        'tos-cn-avt-0015_abc123.jpeg~tplv-obj.image?x-expires=1700000100&x-signature=sigAAA'
    )
    url_b = (
        'https://p11-webcast.douyinpic.com/img/aweme/100x100/aweme-avatar/'
        'tos-cn-avt-0015_abc123.jpeg~tplv-obj.image?x-expires=1700099999&x-signature=sigBBB'
    )
    url_diff = (
        'https://p3-webcast.douyinpic.com/img/aweme/100x100/aweme-avatar/'
        'tos-cn-avt-0015_xyz999.jpeg~tplv-obj.image?x-expires=1700000100&x-signature=sigAAA'
    )

    key_a = normalize_avatar_key(url_a)
    key_b = normalize_avatar_key(url_b)
    key_diff = normalize_avatar_key(url_diff)

    assert key_a is not None
    assert len(key_a) == 40
    assert key_a == key_b
    assert key_a != key_diff

    uri_thumb = normalize_avatar_key(url_a, '100x100/aweme-avatar/tos-cn-avt-0015_abc123')
    uri_medium = normalize_avatar_key(url_b, '720x720/aweme-avatar/tos-cn-avt-0015_abc123')
    uri_bare = normalize_avatar_key(url_b, 'aweme-avatar/tos-cn-avt-0015_abc123')
    assert uri_thumb == uri_medium == uri_bare
    assert uri_thumb != normalize_avatar_key(url_diff, '100x100/aweme-avatar/tos-cn-avt-0015_xyz999')

    assert normalize_avatar_key('javascript:alert(1)') is None
    assert normalize_avatar_key('ftp://example.com/a.jpg') is None
    assert normalize_avatar_key('https://user:pass@p3-webcast.douyinpic.com/a.jpg') is None
    assert normalize_avatar_key('') is None
    assert normalize_avatar_key(None) is None


def test_is_trackable_user_id_and_extract_avatar_from_proto():
    assert is_trackable_user_id('10086') is True
    assert is_trackable_user_id('anon_观众_0') is False
    assert is_trackable_user_id('ANON_123') is False
    assert is_trackable_user_id('') is False
    assert is_trackable_user_id('   ') is False
    assert is_trackable_user_id(None) is False

    thumb_user = protocol.User(
        id=1,
        nick_name='甲',
        avatar_thumb=protocol.Image(
            url_list_list=['not-a-url', 'https://p3-webcast.douyinpic.com/img/thumb.jpeg'],
            uri='100x100/thumb-uri',
        ),
        avatar_medium=protocol.Image(
            url_list_list=['https://p3-webcast.douyinpic.com/img/medium.jpeg'],
            uri='720x720/medium-uri',
        ),
    )
    obs = extract_avatar_from_proto(thumb_user)
    assert obs is not None
    assert obs.source_url == 'https://p3-webcast.douyinpic.com/img/thumb.jpeg'
    assert obs.avatar_uri == '100x100/thumb-uri'

    medium_only_user = protocol.User(
        id=2,
        nick_name='乙',
        avatar_medium=protocol.Image(
            url_list_list=['https://p11-webcast.douyinpic.com/img/medium.jpeg'],
            uri='720x720/medium-uri',
        ),
    )
    obs_medium = extract_avatar_from_proto(medium_only_user)
    assert obs_medium is not None
    assert obs_medium.source_url == 'https://p11-webcast.douyinpic.com/img/medium.jpeg'
    assert obs_medium.avatar_uri == '720x720/medium-uri'
    assert extract_avatar_from_proto(protocol.User(id=3, nick_name='丙')) is None


def test_observe_dedupes_cdn_rotation_handles_a_b_a_and_skips_anon(svc, tmp_path):
    avatar_svc = AvatarHistoryService(
        svc,
        cache_dir=tmp_path,
        enabled=True,
        local_cache_enabled=False,
    )
    try:
        t1 = datetime(2026, 6, 1, 20, 0, tzinfo=CHINA_TZ)
        t2 = datetime(2026, 6, 2, 20, 0, tzinfo=CHINA_TZ)
        t3 = datetime(2026, 6, 3, 20, 0, tzinfo=CHINA_TZ)
        t4 = datetime(2026, 6, 4, 20, 0, tzinfo=CHINA_TZ)

        url_a1 = 'https://p3-webcast.douyinpic.com/aweme/100x100/avatar_one.jpeg?x-expires=100&x-signature=aaa'
        url_a2 = 'https://p11-webcast.douyinpic.com/aweme/100x100/avatar_one.jpeg?x-expires=999&x-signature=bbb'
        url_b = 'https://p3-webcast.douyinpic.com/aweme/100x100/avatar_two.jpeg?x-expires=1000&x-signature=ccc'
        url_a3 = 'https://p26-webcast.douyinpic.com/aweme/100x100/avatar_one.jpeg?x-expires=2000&x-signature=ddd'

        assert avatar_svc.observe('u_1001', url_a1, avatar_uri='100x100/avatar_one', user_name='同名用户', observed_at=t1) is not None
        assert avatar_svc.observe('u_1001', url_a2, avatar_uri='720x720/avatar_one', user_name='同名用户', observed_at=t2) is None
        assert avatar_svc.observe('u_1001', url_b, avatar_uri='100x100/avatar_two', user_name='同名用户', observed_at=t3) is not None
        assert avatar_svc.observe('u_1001', url_a3, avatar_uri='100x100/avatar_one', user_name='同名用户', observed_at=t4) is not None
        assert avatar_svc.observe('anon_路人_0', url_b, user_name='路人', observed_at=t4) is None

        history = svc.get_user_avatar_history('u_1001', cache_dir=tmp_path)
        assert len(history) == 2
        assert history[0]['is_current'] is True
        assert history[0]['fallback_url'] == url_a3
        assert history[0]['seen_count'] == 2
        assert history[0]['first_seen_at'].startswith('2026-06-01')
        assert history[0]['last_seen_at'].startswith('2026-06-04')

        assert history[1]['is_current'] is False
        assert history[1]['fallback_url'] == url_b
        assert history[1]['seen_count'] == 1

        with svc.get_session() as db:
            assert db.query(UserAvatarHistory).filter_by(user_id='anon_路人_0').count() == 0
    finally:
        avatar_svc.close()


def test_out_of_order_record_preserves_newer_metadata_and_earlier_first_seen(svc, tmp_path):
    url_new = 'https://p3-webcast.douyinpic.com/aweme/100x100/order.jpeg?x-signature=new'
    url_old = 'https://p11-webcast.douyinpic.com/aweme/100x100/order.jpeg?x-signature=old'
    key = normalize_avatar_key(url_new)

    svc.record_user_avatar(
        'u_order', key, url_new, observed_user_name='较新名字',
        observed_at=datetime(2026, 6, 5, 12, 0, tzinfo=CHINA_TZ),
    )
    svc.record_user_avatar(
        'u_order', key, url_old, observed_user_name='更早名字',
        observed_at=datetime(2026, 6, 1, 12, 0, tzinfo=CHINA_TZ),
    )

    history = svc.get_user_avatar_history('u_order', cache_dir=tmp_path)
    assert len(history) == 1
    assert history[0]['fallback_url'] == url_new
    assert history[0]['observed_user_name'] == '较新名字'
    assert history[0]['first_seen_at'].startswith('2026-06-01')
    assert history[0]['last_seen_at'].startswith('2026-06-05')
    assert svc.get_user_former_names('u_order', '较新名字') == ['更早名字']


def test_atomic_local_caching_rejects_invalid_payloads_and_retries_on_refreshed_url(svc, tmp_path):
    downloads = []
    flaky_calls = {'count': 0}

    def mock_downloader(url):
        downloads.append(url)
        if 'good.png' in url:
            return ('image/png', VALID_PNG)
        if 'good.webp' in url:
            return ('image/webp', VALID_WEBP)
        if 'good.gif' in url:
            return ('image/gif', VALID_GIF)
        if 'bad-type.jpg' in url:
            return ('text/html', VALID_JPEG)
        if 'bad-svg.jpg' in url:
            return ('image/svg+xml', b'<svg></svg>')
        if 'bad-magic.png' in url:
            return ('image/png', b'not-a-png')
        if 'oversized.jpg' in url:
            return ('image/jpeg', VALID_JPEG + b'x' * 2048)
        if 'flaky.jpg' in url:
            flaky_calls['count'] += 1
            if flaky_calls['count'] == 1:
                raise RuntimeError('transient timeout')
            return ('image/jpeg', VALID_JPEG)
        return None

    avatar_svc = AvatarHistoryService(
        svc,
        cache_dir=tmp_path,
        enabled=True,
        local_cache_enabled=True,
        max_bytes=512,
        downloader=mock_downloader,
        dedupe_ttl_seconds=3600,
    )
    try:
        good_png = 'https://p3-webcast.douyinpic.com/aweme/100x100/good.png?x-expires=1'
        good_webp = 'https://p3-webcast.douyinpic.com/aweme/100x100/good.webp?x-expires=1'
        good_gif = 'https://p3-webcast.douyinpic.com/aweme/100x100/good.gif?x-expires=1'
        bad_type = 'https://p3-webcast.douyinpic.com/aweme/100x100/bad-type.jpg?x-expires=1'
        bad_svg = 'https://p3-webcast.douyinpic.com/aweme/100x100/bad-svg.jpg?x-expires=1'
        bad_magic = 'https://p3-webcast.douyinpic.com/aweme/100x100/bad-magic.png?x-expires=1'
        oversized = 'https://p3-webcast.douyinpic.com/aweme/100x100/oversized.jpg?x-expires=1'
        flaky_v1 = 'https://p3-webcast.douyinpic.com/aweme/100x100/flaky.jpg?x-expires=1'
        flaky_v2 = 'https://p11-webcast.douyinpic.com/aweme/100x100/flaky.jpg?x-expires=2'

        for idx, url in enumerate((good_png, good_webp, good_gif, bad_type, bad_svg, bad_magic, oversized, flaky_v1)):
            avatar_svc.observe(
                'u_cache', url, user_name='缓存用户',
                observed_at=datetime(2026, 6, 1, 10, idx, tzinfo=CHINA_TZ),
            )
        assert avatar_svc.flush(timeout=5.0) is True

        flaky_key = normalize_avatar_key(flaky_v1)
        with svc.get_session() as db:
            assert db.query(UserAvatarHistory).filter_by(user_id='u_cache', avatar_key=flaky_key).one().fetch_status == FETCH_STATUS_FAILED

        avatar_svc.observe(
            'u_cache', flaky_v2, user_name='缓存用户',
            observed_at=datetime(2026, 6, 1, 10, 20, tzinfo=CHINA_TZ),
        )
        assert avatar_svc.flush(timeout=5.0) is True

        avatar_svc.observe(
            'u_cache',
            'https://p11-webcast.douyinpic.com/aweme/100x100/good.png?x-expires=999',
            user_name='缓存用户改名',
            observed_at=datetime(2026, 6, 1, 10, 25, tzinfo=CHINA_TZ),
        )
        assert avatar_svc.flush(timeout=5.0) is True
        assert [u for u in downloads if 'good.png' in u] == [good_png]

        history = svc.get_user_avatar_history('u_cache', cache_dir=tmp_path)
        by_key = {item['avatar_key']: item for item in history}

        good_key = normalize_avatar_key(good_png)
        webp_key = normalize_avatar_key(good_webp)
        gif_key = normalize_avatar_key(good_gif)
        assert by_key[good_key]['cached'] is True
        assert by_key[good_key]['url'] == f'/avatar_img/{good_key[:2]}/{good_key}.png'
        assert by_key[webp_key]['url'].endswith('.webp')
        assert by_key[gif_key]['url'].endswith('.gif')
        assert by_key[flaky_key]['cached'] is True
        assert by_key[flaky_key]['url'].endswith('.jpg')

        cached_file = tmp_path / good_key[:2] / f'{good_key}.png'
        assert cached_file.read_bytes() == VALID_PNG
        assert [p.name for p in cached_file.parent.iterdir()] == [f'{good_key}.png']

        for rejected_url in (bad_type, bad_svg, bad_magic, oversized):
            rkey = normalize_avatar_key(rejected_url)
            assert by_key[rkey]['cached'] is False
            assert by_key[rkey]['url'] == rejected_url

        assert resolve_avatar_url('../../etc/passwd', good_png, tmp_path) == (good_png, False)
        cached_file.unlink()
        assert resolve_avatar_url(f'{good_key[:2]}/{good_key}.png', good_png, tmp_path) == (good_png, False)
    finally:
        avatar_svc.close()


def test_default_downloader_blocks_ssrf_and_unsafe_redirects(svc, tmp_path):
    called_urls = []

    class FakeResp:
        def __init__(self, status_code, headers=None, chunks=()):
            self.status_code = status_code
            self.headers = headers or {}
            self._chunks = chunks

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def iter_content(self, chunk_size=16384):
            yield from self._chunks

    def fake_get(url, **kwargs):
        assert kwargs.get('allow_redirects') is False
        called_urls.append(url)
        if 'redirect-internal' in url:
            return FakeResp(302, headers={'Location': 'http://127.0.0.1/admin'})
        if 'redirect-untrusted' in url:
            return FakeResp(302, headers={'Location': 'https://evil.example/a.jpg'})
        if 'redirect-valid' in url:
            return FakeResp(302, headers={'Location': 'https://p11-webcast.douyinpic.com/final.jpg'})
        return FakeResp(200, headers={'Content-Type': 'image/jpeg'}, chunks=(VALID_JPEG,))

    avatar_svc = AvatarHistoryService(
        svc,
        cache_dir=tmp_path,
        enabled=True,
        local_cache_enabled=True,
        dedupe_ttl_seconds=0,
    )
    try:
        with (
            patch('services.avatar_history.config.get_proxy_config', return_value=None),
            patch('services.avatar_history.socket.getaddrinfo', return_value=[(2, 1, 6, '', ('110.242.68.66', 443))]),
            patch('services.avatar_history.requests.get', side_effect=fake_get),
        ):
            for blocked_url in (
                'http://127.0.0.1/secret.jpg',
                'http://169.254.169.254/latest/meta-data/',
                'http://localhost:7654/api/rooms',
                'https://p3-webcast.douyinpic.com:8443/avatar.jpg',
                'https://evil.example/avatar.jpg',
            ):
                avatar_svc.observe('u_ssrf', blocked_url, user_name='探测者')
            assert avatar_svc.flush(timeout=5.0) is True
            assert called_urls == []

            avatar_svc.observe('u_ssrf', 'https://p3-webcast.douyinpic.com/redirect-internal.jpg', user_name='探测者')
            avatar_svc.observe('u_ssrf', 'https://p3-webcast.douyinpic.com/redirect-untrusted.jpg', user_name='探测者')
            assert avatar_svc.flush(timeout=5.0) is True
            assert called_urls == [
                'https://p3-webcast.douyinpic.com/redirect-internal.jpg',
                'https://p3-webcast.douyinpic.com/redirect-untrusted.jpg',
            ]

            avatar_svc.observe('u_ssrf', 'https://p3-webcast.douyinpic.com/redirect-valid.jpg', user_name='正常用户')
            assert avatar_svc.flush(timeout=5.0) is True
            assert called_urls[-1] == 'https://p11-webcast.douyinpic.com/final.jpg'

        with (
            patch('services.avatar_history.config.get_proxy_config', return_value=None),
            patch('services.avatar_history.socket.getaddrinfo', return_value=[(2, 1, 6, '', ('10.0.0.5', 443))]),
            patch('services.avatar_history.requests.get', side_effect=fake_get),
        ):
            before = len(called_urls)
            avatar_svc.observe('u_ssrf', 'https://p3-webcast.douyinpic.com/dns-rebinding.jpg', user_name='探测者')
            assert avatar_svc.flush(timeout=5.0) is True
            assert len(called_urls) == before
    finally:
        avatar_svc.close()


def test_ws_handlers_capture_avatars_outside_lock_and_manager_shutdown_closes_worker(svc, tmp_path):
    svc.create_live_room('room_av', anchor_name='头像测试主播')
    live_session = svc.create_live_session('room_av', anchor_name='头像测试主播', status='live')

    lock_held_during_observe = []
    avatar_svc = AvatarHistoryService(
        svc,
        cache_dir=tmp_path,
        enabled=True,
        local_cache_enabled=True,
        downloader=lambda url: ('image/jpeg', VALID_JPEG),
        dedupe_ttl_seconds=0,
    )
    manager = room_manager_module.RoomManager(svc, socketio=Mock(), avatar_history_service=avatar_svc)
    room = room_manager_module.MonitoredRoom('room_av', manager)
    room.anchor_name = '头像测试主播'
    fake_socketio = Mock()

    orig_observe = avatar_svc.observe

    def observing_probe(*args, **kwargs):
        acquired = room.data_lock.acquire(blocking=False)
        if acquired:
            room.data_lock.release()
        lock_held_during_observe.append(not acquired)
        return orig_observe(*args, **kwargs)

    avatar_svc.observe = observing_probe

    with patch('crawler.DouyinLiveWebFetcher'):
        fetcher = WebDouyinLiveFetcher('room_av', svc, fake_socketio, room)
        fetcher.current_session_id = live_session.id
        fetcher.log = Mock()

    def make_user(uid, name, avatar_path, uri, use_medium=False):
        img = protocol.Image(
            url_list_list=[f'https://p3-webcast.douyinpic.com/aweme/100x100/{avatar_path}.jpeg?x-expires=1'],
            uri=uri,
        )
        if use_medium:
            return protocol.User(id=int(uid), id_str=str(uid), nick_name=name, avatar_medium=img)
        return protocol.User(id=int(uid), id_str=str(uid), nick_name=name, avatar_thumb=img)

    fetcher._handle_chat_message(protocol.ChatMessage(
        user=make_user(5001, '弹幕名', 'av_chat', '100x100/av_chat'),
        content='普通弹幕',
    ))
    fetcher._handle_emoji_chat_message(protocol.EmojiChatMessage(
        user=make_user(5001, '表情名', 'av_emoji', '100x100/av_emoji', use_medium=True),
        default_content='[点赞]',
    ))
    fetcher._handle_gift_message(SimpleNamespace(
        user=make_user(5001, '送礼名', 'av_gift', '100x100/av_gift'),
        gift=SimpleNamespace(name='小心心', diamond_count=1),
        gift_id=101,
        trace_id='trace_av_gift',
        group_count=1,
        group_id=0,
        combo_count=0,
    ))
    fetcher._handle_like_message(protocol.LikeMessage(
        user=make_user(5001, '点赞名', 'av_like', '100x100/av_like'),
        count=5,
        total=0,
    ))

    assert lock_held_during_observe == [False, False, False, False]
    assert avatar_svc.flush(timeout=5.0) is True

    history = svc.get_user_avatar_history('5001', cache_dir=tmp_path)
    assert len(history) == 4
    assert {item['observed_user_name'] for item in history} == {'弹幕名', '表情名', '送礼名', '点赞名'}

    contrib = svc.get_user_contribution('room_av', '5001')
    assert contrib.user_avatar.endswith('av_like.jpeg?x-expires=1')

    manager.shutdown()
    assert avatar_svc._worker_thread is None or not avatar_svc._worker_thread.is_alive()


def test_get_user_messages_resolves_latest_name_and_preserves_same_avatar_renames(svc, tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'AVATAR_CACHE_DIR', str(tmp_path))
    svc.create_live_room('room_card', anchor_name='资料卡主播')
    svc.create_live_room('room_other', anchor_name='另一主播')
    old_session = svc.create_live_session('room_card', anchor_name='资料卡主播', status='ended')

    avatar_svc = AvatarHistoryService(
        svc,
        cache_dir=tmp_path,
        enabled=True,
        local_cache_enabled=True,
        downloader=lambda url: ('image/jpeg', VALID_JPEG),
        dedupe_ttl_seconds=0,
    )
    try:
        old_url = 'https://p3-webcast.douyinpic.com/aweme/100x100/old_avatar.jpg?x-expires=1'
        new_url = 'https://p3-webcast.douyinpic.com/aweme/100x100/new_avatar.jpg?x-expires=2'

        avatar_svc.observe('u_hist', old_url, user_name='头像旧名一', observed_at=datetime(2026, 5, 1, 10, 0, tzinfo=CHINA_TZ))
        avatar_svc.observe('u_hist', old_url, user_name='同头像点赞改名', observed_at=datetime(2026, 5, 1, 12, 0, tzinfo=CHINA_TZ))
        avatar_svc.observe('u_hist', new_url, user_name='当前昵称', observed_at=datetime(2026, 5, 6, 12, 0, tzinfo=CHINA_TZ))
        assert avatar_svc.flush(timeout=5.0) is True

        svc.save_chat_message(
            'room_card', live_session_id=old_session.id, user_id='u_hist', user_name='弹幕旧名', content='早年弹幕',
            created_at=datetime(2026, 5, 2, 10, 0, tzinfo=CHINA_TZ),
        )
        svc.save_chat_message(
            'room_card', live_session_id=old_session.id, user_id='u_hist', user_name='   ', content='空白名弹幕',
            created_at=datetime(2026, 5, 2, 12, 0, tzinfo=CHINA_TZ),
        )
        svc.save_chat_message(
            'room_card', live_session_id=old_session.id, user_id='u_hist', user_name='\u3164\u2800', content='不可见空白名弹幕',
            created_at=datetime(2026, 5, 2, 13, 0, tzinfo=CHINA_TZ),
        )
        svc.save_gift_message(
            'room_other', user_id='u_hist', user_name='跨房礼物旧名',
            gift_name='玫瑰', gift_count=1, gift_price=10, total_value=10,
            created_at=datetime(2026, 5, 4, 10, 0, tzinfo=CHINA_TZ),
        )
        svc.save_gift_message(
            'room_card', user_id='u_hist', user_name='当前昵称',
            gift_name='玫瑰', gift_count=10, gift_price=1, total_value=10,
            created_at=datetime(2026, 5, 6, 11, 0, tzinfo=CHINA_TZ),
        )
        svc.update_user_contribution(
            'room_card', '资料卡主播', 'u_hist', '当前昵称',
            user_avatar=new_url, chat_count=2, gift_count=10, gift_value=10,
        )

        scoped_res = svc.get_user_messages(live_id='room_card', user_id='u_hist', session_id=old_session.id)
        user = scoped_res['user']
        assert user['nickname'] == '当前昵称'
        assert user['avatar'].startswith('/avatar_img/')
        assert user['avatar_fallback'] == new_url
        assert len(user['avatar_history']) == 2
        assert user['avatar_history'][0]['is_current'] is True
        assert user['avatar_history'][0]['cached'] is True
        assert user['avatar_history'][0]['url'] == user['avatar']
        assert user['avatar_history'][1]['is_current'] is False

        assert '当前昵称' not in user['former_names']
        assert user['former_names'][:2] == ['跨房礼物旧名', '弹幕旧名']
        assert '头像旧名一' in user['former_names']
        assert '同头像点赞改名' in user['former_names']

        legacy_url = 'https://p3-webcast.douyinpic.com/aweme/100x100/legacy.jpg'
        svc.update_user_contribution(
            'room_card', '资料卡主播', 'u_legacy', '老用户',
            user_avatar=legacy_url, chat_count=1,
        )
        legacy_res = svc.get_user_messages(live_id='room_card', user_id='u_legacy')
        assert legacy_res['user']['avatar'] == legacy_url
        assert legacy_res['user']['avatar_history'] == []
        assert legacy_res['user']['former_names'] == []
    finally:
        avatar_svc.close()


def test_avatar_img_route_enforces_auth_blocks_traversal_and_sets_private_cache(tmp_path, monkeypatch):
    import app as app_module

    cache_dir = tmp_path / 'avatars'
    avatar_file = cache_dir / 'ab' / ('ab' + '0' * 38 + '.jpg')
    avatar_file.parent.mkdir(parents=True, exist_ok=True)
    avatar_file.write_bytes(VALID_JPEG)

    outside_secret = tmp_path / 'secret.txt'
    outside_secret.write_text('do-not-leak', encoding='utf-8')
    escape_link = cache_dir / 'ab' / 'escape.jpg'
    escape_link.symlink_to(outside_secret)

    monkeypatch.setitem(app_module.app.config, 'TESTING', True)
    monkeypatch.setattr(app_module.config, 'AUTH_REQUIRED', True)
    monkeypatch.setattr(app_module.config, 'AVATAR_CACHE_DIR', str(cache_dir))
    monkeypatch.setattr(app_module, 'initialize_once_async', lambda: None)

    rel_url = f'/avatar_img/ab/{avatar_file.name}'
    client = app_module.app.test_client()

    unauth = client.get(rel_url)
    assert unauth.status_code == 302
    assert '/login' in unauth.headers.get('Location', '')
    assert unauth.data != VALID_JPEG

    with client.session_transaction() as sess:
        sess['authenticated'] = True
        sess['username'] = 'tester'

    authed = client.get(rel_url)
    assert authed.status_code == 200
    assert authed.data == VALID_JPEG
    assert 'private' in authed.headers.get('Cache-Control', '')
    assert 'public' not in authed.headers.get('Cache-Control', '')
    assert authed.headers.get('X-Content-Type-Options') == 'nosniff'

    etag = authed.headers.get('ETag')
    if etag:
        not_modified = client.get(rel_url, headers={'If-None-Match': etag})
        assert not_modified.status_code == 304
        assert 'private' in not_modified.headers.get('Cache-Control', '')
        assert not_modified.headers.get('X-Content-Type-Options') == 'nosniff'

    partial = client.get(rel_url, headers={'Range': 'bytes=0-7'})
    assert partial.status_code == 206
    assert 'private' in partial.headers.get('Cache-Control', '')
    assert partial.headers.get('X-Content-Type-Options') == 'nosniff'

    for bad_path in (
        '/avatar_img/../secret.txt',
        '/avatar_img/%2e%2e/secret.txt',
        '/avatar_img/ab/../../secret.txt',
        '/avatar_img/ab/escape.jpg',
        '/avatar_img/ab/missing.jpg',
    ):
        resp = client.get(bad_path)
        assert resp.status_code == 404
        assert b'do-not-leak' not in resp.data


def test_configured_database_upsert_out_of_order_and_cache_guard(data_service, tmp_path):
    url_new = 'https://p3-webcast.douyinpic.com/aweme/100x100/mysql_order.jpeg?x-signature=new'
    url_old = 'https://p11-webcast.douyinpic.com/aweme/100x100/mysql_order.jpeg?x-signature=old'
    key = normalize_avatar_key(url_new)

    data_service.record_user_avatar(
        'u_db_order', key, url_new, avatar_uri='100x100/new_uri', observed_user_name='较新昵称',
        observed_at=datetime(2026, 6, 5, 12, 0, tzinfo=CHINA_TZ),
    )
    data_service.record_user_avatar(
        'u_db_order', key, url_old, avatar_uri='100x100/old_uri', observed_user_name='更早昵称',
        observed_at=datetime(2026, 6, 1, 12, 0, tzinfo=CHINA_TZ),
    )

    history = data_service.get_user_avatar_history('u_db_order', cache_dir=tmp_path)
    assert len(history) == 1
    assert history[0]['fallback_url'] == url_new
    assert history[0]['observed_user_name'] == '较新昵称'
    assert history[0]['seen_count'] == 2
    assert history[0]['first_seen_at'].startswith('2026-06-01')
    assert history[0]['last_seen_at'].startswith('2026-06-05')
    assert data_service.get_user_former_names('u_db_order', '较新昵称') == ['更早昵称']

    assert data_service.mark_user_avatar_cache_result(
        'u_db_order', key, local_path=f'{key[:2]}/{key}.jpg', fetch_status=FETCH_STATUS_CACHED
    ) is True
    assert data_service.mark_user_avatar_cache_result(
        'u_db_order', key, fetch_status=FETCH_STATUS_FAILED
    ) is False
    with data_service.get_session() as db:
        row = db.query(UserAvatarHistory).filter_by(user_id='u_db_order', avatar_key=key).one()
        assert row.fetch_status == FETCH_STATUS_CACHED
        assert row.avatar_uri == '100x100/new_uri'
        assert set(row.observed_names or []) == {'较新昵称', '更早昵称'}

    cache_dir = tmp_path / 'mysql_avatars'
    cached_file = cache_dir / key[:2] / f'{key}.jpg'
    cached_file.parent.mkdir(parents=True, exist_ok=True)
    cached_file.write_bytes(VALID_JPEG)
    cleanup_res = data_service.cleanup_old_data(90, avatar_cache_dir=cache_dir)
    assert cleanup_res['avatar_history_deleted'] == 1
    assert cleanup_res['avatar_files_deleted'] == 1
    assert not cached_file.exists()


def test_cleanup_old_data_prunes_expired_avatars_and_preserves_shared_files(svc, tmp_path):
    cache_dir = tmp_path / 'avatars'
    avatar_svc = AvatarHistoryService(
        svc,
        cache_dir=cache_dir,
        enabled=True,
        local_cache_enabled=True,
        downloader=lambda url: ('image/jpeg', VALID_JPEG),
        dedupe_ttl_seconds=0,
    )
    now = get_china_now()
    old_ts = now - timedelta(days=120)
    recent_ts = now - timedelta(days=5)

    try:
        only_old_url = 'https://p3-webcast.douyinpic.com/aweme/100x100/expired_only.jpg?x-expires=1'
        shared_url = 'https://p3-webcast.douyinpic.com/aweme/100x100/shared_avatar.jpg?x-expires=2'
        pending_shared_url = 'https://p3-webcast.douyinpic.com/aweme/100x100/pending_shared.jpg?x-expires=3'

        avatar_svc.observe('u_old_only', only_old_url, user_name='过期用户', observed_at=old_ts)
        avatar_svc.observe('u_old_shared', shared_url, user_name='过期共享', observed_at=old_ts)
        avatar_svc.observe('u_active_shared', shared_url, user_name='活跃共享', observed_at=recent_ts)
        avatar_svc.observe('u_old_pending', pending_shared_url, user_name='过期已缓存', observed_at=old_ts)
        assert avatar_svc.flush(timeout=5.0) is True

        pending_key = normalize_avatar_key(pending_shared_url)
        svc.record_user_avatar('u_new_pending', pending_key, pending_shared_url, observed_user_name='活跃待下载', observed_at=recent_ts)

        only_old_key = normalize_avatar_key(only_old_url)
        shared_key = normalize_avatar_key(shared_url)
        only_old_file = cache_dir / only_old_key[:2] / f'{only_old_key}.jpg'
        shared_file = cache_dir / shared_key[:2] / f'{shared_key}.jpg'
        pending_file = cache_dir / pending_key[:2] / f'{pending_key}.jpg'
        assert only_old_file.is_file()
        assert shared_file.is_file()
        assert pending_file.is_file()

        outside = tmp_path / 'outside.jpg'
        outside.write_bytes(VALID_JPEG)
        sym_key = normalize_avatar_key('https://p3-webcast.douyinpic.com/aweme/100x100/sym.jpg')
        sym_dir = cache_dir / sym_key[:2]
        sym_dir.mkdir(parents=True, exist_ok=True)
        sym_link = sym_dir / f'{sym_key}.jpg'
        sym_link.symlink_to(outside)
        svc.record_user_avatar('u_sym', sym_key, 'https://p3-webcast.douyinpic.com/aweme/100x100/sym.jpg', observed_at=old_ts)
        svc.mark_user_avatar_cache_result('u_sym', sym_key, local_path=f'{sym_key[:2]}/{sym_key}.jpg', fetch_status=FETCH_STATUS_CACHED)

        assert svc.cleanup_old_data(0, avatar_cache_dir=cache_dir).get('message')
        assert only_old_file.is_file()

        result = svc.cleanup_old_data(90, avatar_cache_dir=cache_dir)
        assert result['avatar_history_deleted'] == 4
        assert result['avatar_files_deleted'] == 1
        assert not only_old_file.exists()
        assert shared_file.is_file()
        assert pending_file.is_file()
        assert outside.is_file()
        assert len(svc.get_user_avatar_history('u_old_only', cache_dir=cache_dir)) == 0
        assert len(svc.get_user_avatar_history('u_active_shared', cache_dir=cache_dir)) == 1
        assert len(svc.get_user_avatar_history('u_new_pending', cache_dir=cache_dir)) == 1
    finally:
        avatar_svc.close()


def test_backfill_avatar_history_is_idempotent_and_caches_multi_avatar_users(data_service, tmp_path):
    from models.database import UserContribution
    from scripts.backfill_avatar_history import backfill_avatar_history_db, cache_pending_avatars

    data_service.create_live_room('bf_room_1', anchor_name='回填主播1')
    data_service.create_live_room('bf_room_2', anchor_name='回填主播2')

    t_old = datetime(2026, 3, 1, 10, 0)
    t_mid = datetime(2026, 4, 1, 10, 0)
    t_live = datetime(2026, 12, 12, 8, 0)

    url_old = 'https://p3.douyinpic.com/aweme/100x100/bf_old.jpg?from=1'
    url_new = 'https://p11.douyinpic.com/aweme/100x100/bf_new.jpg?from=1'
    url_single = 'https://p26.douyinpic.com/aweme/100x100/bf_single.jpg?from=1'

    with data_service.get_session() as db:
        db.add_all([
            UserContribution(
                live_id='bf_room_1', anchor_name='回填主播1', user_id='u_multi', user_name='旧名',
                user_avatar=url_old, created_at=t_old, updated_at=t_old,
            ),
            UserContribution(
                live_id='bf_room_2', anchor_name='回填主播2', user_id='u_multi', user_name='新名',
                user_avatar=url_new, created_at=t_mid, updated_at=t_mid,
            ),
            UserContribution(
                live_id='bf_room_1', anchor_name='回填主播1', user_id='u_single', user_name='单图用户',
                user_avatar=url_single, created_at=t_old, updated_at=t_old,
            ),
            UserContribution(
                live_id='bf_room_1', anchor_name='回填主播1', user_id='anon_忽略_0', user_name='匿名',
                user_avatar=url_single, created_at=t_old, updated_at=t_old,
            ),
        ])
        db.commit()

    new_key = normalize_avatar_key(url_new)
    data_service.record_user_avatar(
        'u_multi', new_key, 'https://p3.douyinpic.com/aweme/100x100/bf_new.jpg?from=live',
        observed_user_name='实时最新名', observed_at=t_live,
    )
    data_service.mark_user_avatar_cache_result(
        'u_multi', new_key, local_path=f'{new_key[:2]}/{new_key}.jpg', fetch_status=FETCH_STATUS_CACHED
    )

    first_run = backfill_avatar_history_db(data_service, batch_size=2)
    assert first_run['scanned_rows'] == 4
    assert first_run['skipped_rows'] == 1
    assert first_run['unique_avatar_rows'] == 3
    assert first_run['multi_avatar_users'] == 1

    second_run = backfill_avatar_history_db(data_service, batch_size=2)
    assert second_run['unique_avatar_rows'] == 3

    with data_service.get_session() as db:
        multi_new = db.query(UserAvatarHistory).filter_by(user_id='u_multi', avatar_key=new_key).one()
        assert multi_new.fetch_status == FETCH_STATUS_CACHED
        assert multi_new.observed_user_name == '实时最新名'
        assert multi_new.first_seen_at == t_mid
        assert multi_new.last_seen_at == t_live
        assert multi_new.seen_count == 1
        assert db.query(UserAvatarHistory).filter_by(user_id='anon_忽略_0').count() == 0

    downloads = []

    def fake_dl(url):
        downloads.append(url)
        return ('image/jpeg', VALID_JPEG)

    cache_dir = tmp_path / 'bf_cache'
    av_svc = AvatarHistoryService(
        data_service,
        cache_dir=cache_dir,
        enabled=True,
        local_cache_enabled=True,
        downloader=fake_dl,
    )
    try:
        cache_stats = cache_pending_avatars(
            data_service,
            cache_dir=cache_dir,
            only_multi_avatar=True,
            concurrency=2,
            delay_seconds=0,
            avatar_service=av_svc,
        )
    finally:
        av_svc.close()

    assert cache_stats['pending_rows'] == 1
    assert cache_stats['downloaded'] == 1
    assert downloads == [url_old]
    old_key = normalize_avatar_key(url_old)
    assert (cache_dir / old_key[:2] / f'{old_key}.jpg').is_file()
    with data_service.get_session() as db:
        single_row = db.query(UserAvatarHistory).filter_by(user_id='u_single').one()
        assert single_row.fetch_status == 'pending'
