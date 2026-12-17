import json
import threading
import time
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.parse import parse_qs, urlparse

import pytest
import requests

import config
from crawler.fetcher import DouyinLiveWebFetcher, LiveDetection
from models.database import CHINA_TZ
from protobuf.douyin import Message, PushFrame, Response
from services.room_manager import MonitoredRoom
from ws_handlers.handlers import WebDouyinLiveFetcher


@pytest.fixture(autouse=True)
def clean_db(monkeypatch):
    monkeypatch.setattr(config, 'ANTI_DETECTION_ENABLED', False)
    monkeypatch.setattr(config, 'MONITOR_REFLOW_ENABLED', False)
    monkeypatch.setattr(config, 'MONITOR_STATUS_POLL_INTERVAL', 90)
    monkeypatch.setattr(config, 'DOUYIN_COOKIE', 'ttwid=fixture')
    monkeypatch.setattr(DouyinLiveWebFetcher, 'get_ac_nonce', lambda self: 'nonce')
    monkeypatch.setattr(DouyinLiveWebFetcher, 'get_ac_signature', lambda self, nonce: 'sig')
    monkeypatch.setattr(DouyinLiveWebFetcher, 'get_a_bogus', lambda self, params: 'sig')


@pytest.fixture
def room():
    service = Mock()
    service.get_current_live_session.return_value = None
    service.get_live_sessions.return_value = []
    manager = SimpleNamespace(data_service=service, active_rooms={}, lock=threading.Lock())
    return MonitoredRoom('test_room', manager)


def mock_status(monkeypatch, statuses, page=r'{\"roomId\":\"1111111111111111111\"}'):
    calls = []
    responses = iter(statuses)

    def get(session, url, **kwargs):
        response = requests.Response()
        response.status_code = 200
        if '/webcast/room/web/enter/' in url:
            status = next(responses, 2)
            calls.append(status)
            data = {'room_status': status, 'user': {'id_str': '321', 'nickname': 'test'}}
            if status == 0:
                data['enter_room_id'] = '2222222222222222222'
            response._content = b'' if status is None else json.dumps({'data': data}).encode()
        else:
            assert url == 'https://live.douyin.com/test_room'
            response._content = page.encode()
        return response

    monkeypatch.setattr(requests.Session, 'get', get)
    return calls


def test_open_on_first_poll_hit_even_if_next_status_would_be_offline(room, monkeypatch):
    calls = mock_status(monkeypatch, [2, 0, 2, 2, 2, 2, 0, 0])
    connections = []
    waits = []

    def connect(core):
        connections.append(core.room_id)
        room.shutdown_event.set()

    def wait(seconds):
        waits.append(seconds)
        return len(waits) > 3

    monkeypatch.setattr(DouyinLiveWebFetcher, 'start', connect)
    monkeypatch.setattr(room.shutdown_event, 'wait', wait)
    room._monitor_loop()
    assert waits == []
    assert calls == [2, 0]
    assert connections == ['2222222222222222222']


def test_unknown_retries_are_bounded_and_confirmed_offline_resets_budget(room, monkeypatch):
    mock_status(monkeypatch, [None, None, None, 2, None, 0])
    waits = []
    monkeypatch.setattr(room.shutdown_event, 'wait', lambda delay: waits.append(delay) or len(waits) > 5)
    assert room._poll_room_status() is True
    assert waits == [3, 5, 90, 90, 3]
    assert room.offline_check_count == 1


def test_peak_requires_distinct_recent_days_and_wraps_midnight(room, monkeypatch):
    from services import live_poll

    now = datetime(2026, 12, 17, 0, 5, tzinfo=CHINA_TZ)
    monkeypatch.setattr(live_poll, 'get_china_now', lambda: now)
    monkeypatch.setattr(config, 'MONITOR_PEAK_POLL_INTERVAL', 12)
    service = room.manager.data_service
    service.get_live_sessions.return_value = [
        SimpleNamespace(start_time=datetime(2026, 12, 16, 23, 55)),
        SimpleNamespace(start_time=datetime(2026, 12, 16, 23, 57)),
        SimpleNamespace(start_time=datetime(2026, 11, 10, 0, 7)),
    ]
    assert live_poll.LivePollSchedule(service, room.live_id).next_delay(0) == 90
    service.get_live_sessions.return_value.append(SimpleNamespace(start_time=now - timedelta(days=2)))
    schedule = live_poll.LivePollSchedule(service, room.live_id)
    assert schedule.next_delay(0) == 12
    assert schedule.next_delay(1) == 3
    assert schedule.next_delay(3) == 90
    now += timedelta(hours=2)
    assert schedule.next_delay(0) == 90


def test_no_history_or_disabled_prediction_preserves_configured_interval(room, monkeypatch):
    from services.live_poll import LivePollSchedule

    service = room.manager.data_service
    service.get_live_sessions.side_effect = RuntimeError('offline')
    assert LivePollSchedule(service, room.live_id).next_delay(0) == 90
    monkeypatch.setattr(config, 'MONITOR_PEAK_POLL_INTERVAL', 0)
    monkeypatch.setattr(config, 'MONITOR_STATUS_POLL_INTERVAL', 2)
    schedule = LivePollSchedule(service, room.live_id)
    assert schedule.next_delay(0) == schedule.next_delay(2) == 2


def test_connection_timing_ignores_empty_frames_and_records_only_first_message(room, monkeypatch):
    service = room.manager.data_service
    ws = Mock()
    handler = WebDouyinLiveFetcher(room.live_id, service, Mock(), room)
    monkeypatch.setattr(handler._fetcher, '_sendHeartbeat', lambda: None)
    monkeypatch.setattr(handler, '_emit_room_stats_throttled', Mock())
    monkeypatch.setattr(handler, '_handle_chat_message', Mock())
    mock_status(monkeypatch, [0])
    assert handler.get_room_status() is True
    handler._wsOnOpen(ws)
    handler._wsOnMessage(ws, bytes(PushFrame(payload=bytes(Response(cursor='empty')))))
    packet = bytes(PushFrame(payload=bytes(Response(messages_list=[Message(method='WebcastChatMessage')]))))
    handler._wsOnMessage(ws, packet)
    handler._wsOnMessage(ws, packet)
    events = service.log_system_event.call_args_list
    assert [c.args[1] for c in events] == ['ws_open', 'first_message']
    opened, first = [c.kwargs['data'] for c in events]
    assert opened['source'] == 'enter'
    assert opened['platform_start_at'] is None
    assert opened['detected_at'] <= opened['ws_open_at'] <= first['first_message_at']
    assert first['ws_open_at'] == opened['ws_open_at']
    assert handler._handle_chat_message.call_count == 2
    handler._fetcher.close()


def test_current_room_page_can_confirm_without_waiting_for_enter(room, monkeypatch):
    page = r'{\"roomId\":\"1111111111111111111\",\"status_str\":\"2\"}'
    calls = mock_status(monkeypatch, [None], page)
    fetcher = DouyinLiveWebFetcher(room.live_id)
    try:
        assert fetcher.get_room_status() is True
        assert not calls
        assert fetcher.live_detection.source == 'page'
        assert fetcher.live_detection.room_id == '1111111111111111111'
    finally:
        fetcher.close()


def test_old_page_cannot_override_new_offline_status(room, monkeypatch):
    page = r'{\"roomId\":\"1111111111111111111\",\"status_str\":\"2\"}'
    mock_status(monkeypatch, [2], page)
    fetcher = DouyinLiveWebFetcher(room.live_id)
    try:
        assert fetcher.room_id == '1111111111111111111'
        fetcher._page_live_at -= 20
        assert fetcher.get_room_status() is False
        assert fetcher.live_detection is None
    finally:
        fetcher.close()


@pytest.mark.parametrize('page', [
    r'{\"roomId\":\"1111111111111111111\",\"owner\":{\"status_str\":\"2\"}}',
    r'{\"roomId\":\"1111111111111111111\"},{\"roomId\":\"3333333333333333333\",\"status_str\":\"2\"}',
    r'{\"roomId\":\"1111111111111111111\",\"status_str\":\"20\"}',
])
def test_unrelated_page_status_never_opens_a_room(room, monkeypatch, page):
    mock_status(monkeypatch, [None], page)
    fetcher = DouyinLiveWebFetcher(room.live_id)
    try:
        assert fetcher.get_room_status() is None
        assert fetcher.live_detection is None
    finally:
        fetcher.close()


def test_stop_during_positive_poll_does_not_start_socket(room, monkeypatch):
    mock_status(monkeypatch, [2, 0])
    start = Mock()
    monkeypatch.setattr(DouyinLiveWebFetcher, 'start', start)

    def stop_on_hit(live_id, event_type, *args, **kwargs):
        if event_type == 'detected':
            room.shutdown_event.set()

    room.manager.data_service.log_system_event.side_effect = stop_on_hit
    monkeypatch.setattr(room.shutdown_event, 'wait', lambda delay: True)
    room._monitor_loop()
    start.assert_not_called()
    assert room.shutdown_event.is_set()


def test_connect_keeps_its_own_credentials_and_does_not_reuse_hit_on_reconnect(room, monkeypatch):
    calls = mock_status(monkeypatch, [2, 0, 2, 2])
    pool = Mock()
    pool.acquire.side_effect = lambda purpose, live_id: SimpleNamespace(
        cookie_id=purpose, cookie='ttwid=' + purpose, user_agent=None, proxy_url=None)
    room.manager.cookie_pool = pool
    room.manager.data_service.get_live_room.return_value = SimpleNamespace(
        auto_reconnect=True, status='monitoring')
    connections = []

    def connect(core):
        connections.append((core.room_id, core.douyin_cookie))
        if len(connections) > 1:
            room.shutdown_event.set()

    waits = []
    monkeypatch.setattr(DouyinLiveWebFetcher, 'start', connect)
    monkeypatch.setattr(config, 'MONITOR_RECONNECT_DELAY', 1)
    monkeypatch.setattr(room.shutdown_event, 'wait', lambda seconds: waits.append(seconds) or len(waits) == 2)
    room._monitor_loop()
    assert calls == [2, 0, 2, 2]
    assert connections == [('2222222222222222222', 'ttwid=room_connect')]
    assert waits == [1, 90]
    pool.release_room.assert_called_once_with(room.live_id)


def test_expired_detection_requires_new_live_evidence(room, monkeypatch):
    room._pending_detection = LiveDetection('123', 1, 'page')
    calls = mock_status(monkeypatch, [2, 2])
    start = Mock(side_effect=room.shutdown_event.set)
    monkeypatch.setattr(DouyinLiveWebFetcher, 'start', start)
    monkeypatch.setattr(room.shutdown_event, 'wait', lambda seconds: True)
    room._monitor_loop()
    assert calls == [2, 2]
    start.assert_not_called()


def test_poll_reuses_http_connection_but_refreshes_room_id(room, monkeypatch):
    sessions = []
    pages = iter(['1111111111111111111', '3333333333333333333'])

    def get(session, url, **kwargs):
        response = requests.Response()
        response.status_code = 200
        if '/webcast/room/web/enter/' in url:
            status = 2 if len(sessions) == 1 else 0
            response._content = json.dumps({'data': {'room_status': status}}).encode()
        else:
            sessions.append(session)
            response._content = json.dumps({'roomId': next(pages)}).encode()
        return response

    waits = []
    monkeypatch.setattr(requests.Session, 'get', get)
    monkeypatch.setattr(room.shutdown_event, 'wait', lambda delay: waits.append(delay) or len(waits) > 1)
    assert room._poll_room_status()
    assert len(sessions) == 2 and sessions[0] is sessions[1]
    assert room._pending_detection.room_id == '3333333333333333333'


@pytest.mark.parametrize('room_id,expected', [('1111111111111111111', 1710000000), ('999', None)])
def test_platform_time_requires_matching_session(room, monkeypatch, room_id, expected):
    def get(*args, **kwargs):
        response = requests.Response()
        response.status_code = 200
        response._content = json.dumps({'data': {
            'room_status': 0, 'data': [{'id_str': room_id, 'start_time': 1710000000}],
        }}).encode()
        return response

    monkeypatch.setattr(requests.Session, 'get', get)
    core = DouyinLiveWebFetcher(room.live_id)
    core.adopt_detection(LiveDetection('1111111111111111111', 1, 'page'))
    try:
        assert core.get_room_status() is True
        assert core.live_detection.platform_start_at == expected
    finally:
        core.close()


OLD_ID = '1111111111111111111'
NEW_ID = '2222222222222222222'


@pytest.fixture
def reflow_http(monkeypatch, room):
    monkeypatch.setattr(config, 'MONITOR_REFLOW_ENABLED', True)
    monkeypatch.setattr(config, 'MONITOR_REFLOW_CACHE_TTL', 300)
    traffic = SimpleNamespace(
        page={'roomId': OLD_ID}, enter={'room_status': 2},
        reflow={'data': {'room': {'id_str': OLD_ID, 'status': 2}}},
        calls=[], probes=[], waits=[],
    )

    def send(session, request, **kwargs):
        url = urlparse(request.url)
        response = requests.Response()
        response.status_code = 200
        if url.path == '/webcast/room/reflow/info/':
            traffic.calls.append('reflow')
            traffic.probes.append((request, kwargs))
            if isinstance(traffic.reflow, Exception):
                raise traffic.reflow
            if isinstance(traffic.reflow, int):
                response.status_code = traffic.reflow
            payload = traffic.reflow
        elif url.path == '/webcast/room/web/enter/':
            traffic.calls.append('enter')
            payload = {'data': traffic.enter}
        else:
            traffic.calls.append('page')
            payload = traffic.page
        response._content = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        return response

    def wait(delay):
        traffic.waits.append(delay)
        if len(traffic.waits) == 1:
            traffic.page = {'roomId': NEW_ID, 'status_str': '2'}
        return len(traffic.waits) > 1

    monkeypatch.setattr(requests.Session, 'send', send)
    monkeypatch.setattr(room.shutdown_event, 'wait', wait)
    return traffic


def test_reflow_hit_reaches_socket_without_web_credentials(room, reflow_http, monkeypatch):
    http = reflow_http
    pool = Mock()
    pool.acquire.side_effect = lambda purpose, live_id: SimpleNamespace(
        cookie_id=purpose, cookie=f'ttwid={purpose}-{pool.acquire.call_count}',
        proxy_url='http://127.0.0.1:9876', user_agent='probe-test')
    room.manager.cookie_pool = pool
    opened = []

    def start(core):
        opened.append((core.room_id, core.live_detection.source, core.douyin_cookie))
        room.shutdown_event.set()

    monkeypatch.setattr(DouyinLiveWebFetcher, 'start', start)
    room._monitor_loop()
    assert len(opened) == 1
    assert opened[0][:2] == (OLD_ID, 'reflow')
    assert opened[0][2].startswith('ttwid=room_connect')
    assert http.calls[-1] == 'reflow'
    assert len(http.probes) == 1
    request, options = http.probes[0]
    url = urlparse(request.url)
    assert url.scheme == 'https' and url.hostname == 'webcast.amemv.com'
    query = parse_qs(url.query)
    assert query['room_id'] == query['room_id_str'] == [OLD_ID]
    assert 'Cookie' not in request.headers and 'Authorization' not in request.headers
    assert options['proxies']['https'] == 'http://127.0.0.1:9876'
    assert options['allow_redirects'] is False
    assert options['timeout']


@pytest.mark.parametrize('result', [
    requests.Timeout(), 429, b'<html></html>', {}, {'data': {'room': None}},
    {'status_code': 1, 'data': {'room': {'id_str': OLD_ID, 'status': 2}}},
    {'data': {'room': {'id_str': OLD_ID, 'status': 4}}},
    {'data': {'room': {'id_str': NEW_ID, 'status': 2}}},
    {'data': {'room': {'id_str': OLD_ID, 'id': int(NEW_ID), 'status': 2}}},
    {'data': {'room': {'status': 2}}},
    {'data': {'room': {'id_str': OLD_ID, 'status': '2'}}},
])
def test_reflow_miss_finds_new_session_in_same_cycle(room, reflow_http, result):
    http = reflow_http
    http.reflow = result
    assert room._poll_room_status()
    assert http.calls == ['page', 'enter', 'reflow', 'page']
    assert http.waits == [90]
    assert room._pending_detection.room_id == NEW_ID
    assert room._pending_detection.source == 'page'
    assert room.offline_check_count == 1


@pytest.mark.parametrize('enabled,ttl', [(False, 300), (True, 0), (True, 1)])
def test_expired_or_disabled_cache_goes_straight_to_page(room, reflow_http, monkeypatch, enabled, ttl):
    monkeypatch.setattr(config, 'MONITOR_REFLOW_ENABLED', enabled)
    monkeypatch.setattr(config, 'MONITOR_REFLOW_CACHE_TTL', ttl)
    real_clock = time.monotonic
    monkeypatch.setattr(time, 'monotonic', lambda: real_clock() + 2 * len(reflow_http.waits))
    assert room._poll_room_status()
    assert reflow_http.calls == ['page', 'enter', 'page']
    assert room._pending_detection.room_id == NEW_ID


def test_reflow_negative_cannot_confirm_end_when_web_is_unknown(room, reflow_http, monkeypatch):
    http = reflow_http
    http.reflow = {'data': {'room': {'id_str': OLD_ID, 'status': 4}}}

    def wait(delay):
        http.waits.append(delay)
        http.enter = {}
        return len(http.waits) == 2

    monkeypatch.setattr(room.shutdown_event, 'wait', wait)
    assert not room._poll_room_status()
    assert http.calls == ['page', 'enter', 'reflow', 'page', 'enter']
    assert http.waits == [90, 3]
    assert room.offline_check_count == 1


def test_reflow_switches_to_new_id_and_stays_isolated_per_monitor(room, reflow_http, monkeypatch):
    http = reflow_http
    http.reflow = {'data': {'room': {'id_str': OLD_ID, 'status': 4}}}

    def wait(delay):
        http.waits.append(delay)
        if len(http.waits) == 1:
            http.enter = {'room_status': 2, 'enter_room_id': NEW_ID}
        else:
            http.reflow = {'data': {'room': {'id_str': NEW_ID, 'status': 2}}}
        return len(http.waits) >= 3

    monkeypatch.setattr(room.shutdown_event, 'wait', wait)
    assert room._poll_room_status()
    assert [parse_qs(urlparse(r.url).query)['room_id'][0] for r, _ in http.probes] == [OLD_ID, NEW_ID]
    assert room._pending_detection.room_id == NEW_ID
    for name in ('another_room', room.live_id):
        other = MonitoredRoom(name, room.manager)
        monkeypatch.setattr(other.shutdown_event, 'wait', lambda delay: True)
        assert not other._poll_room_status()
        assert http.calls[-2:] == ['page', 'enter']
    assert len(http.probes) == 2


def test_reflow_hit_does_not_extend_cache_lifetime(room, reflow_http, monkeypatch):
    http = reflow_http
    clock = Mock(return_value=1000)
    monkeypatch.setattr(time, 'monotonic', clock)
    monkeypatch.setattr(room.shutdown_event, 'wait', lambda delay: True)
    assert not room._poll_room_status()
    clock.return_value += 299
    assert room._poll_room_status()
    assert room._pending_detection.source == 'reflow'
    clock.return_value += 1
    http.page = {'roomId': NEW_ID, 'status_str': '2'}
    assert room._poll_room_status()
    assert room._pending_detection.room_id == NEW_ID
    assert http.calls == ['page', 'enter', 'reflow', 'page']


def test_stopped_monitor_does_not_reuse_previous_session(room, reflow_http, monkeypatch):
    monkeypatch.setattr(room.shutdown_event, 'wait', lambda delay: True)
    assert not room._poll_room_status()
    room.stop(manual=False)
    room.shutdown_event.clear()
    reflow_http.page = {'roomId': NEW_ID, 'status_str': '2'}
    assert room._poll_room_status()
    assert room._pending_detection.room_id == NEW_ID
    assert reflow_http.calls == ['page', 'enter', 'page']
