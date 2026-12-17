import json
import threading
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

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
