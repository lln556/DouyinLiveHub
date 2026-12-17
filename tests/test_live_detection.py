"""Offline playback of the status HTTP responses through the real room monitor."""
import json
import threading
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import requests

import config
from crawler.fetcher import DouyinLiveWebFetcher
from models.database import CHINA_TZ
from services.room_manager import MonitoredRoom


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
