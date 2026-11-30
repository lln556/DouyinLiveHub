from unittest.mock import MagicMock, patch

import pytest

import config
from services.scheduler_service import SchedulerService


@pytest.fixture(autouse=True)
def clean_db():
    return


def test_retention_settings_get_and_post(monkeypatch):
    monkeypatch.setattr(config, 'DATABASE_URL', 'sqlite:///:memory:')
    monkeypatch.setattr(config, 'DATA_RETENTION_DAYS', 90)
    import app as app_module

    app_module.app.config['TESTING'] = True
    client = app_module.app.test_client()
    with client.session_transaction() as sess:
        sess['authenticated'] = True

    with patch.object(app_module, 'update_env_value') as mock_env, \
         patch.object(app_module.scheduler_service, 'sync_cleanup_job') as mock_sync:
        resp = client.get('/api/settings/retention')
        assert resp.status_code == 200
        assert resp.get_json() == {'retention_days': 90, 'cleanup_enabled': True}

        resp = client.post('/api/settings/retention', json={'retention_days': 0})
        assert resp.status_code == 200
        data = resp.get_json()
        assert data['success'] is True
        assert data['retention_days'] == 0
        assert data['cleanup_enabled'] is False
        assert data['persisted'] is True
        assert config.DATA_RETENTION_DAYS == 0
        mock_env.assert_called_once_with('DATA_RETENTION_DAYS', '0')
        mock_sync.assert_called_once()

        resp = client.post('/api/settings/retention', json={'retention_days': 180})
        assert resp.status_code == 200
        assert config.DATA_RETENTION_DAYS == 180
        assert resp.get_json()['cleanup_enabled'] is True

        for bad_payload in [
            {'retention_days': -1},
            {'retention_days': 9999},
            {'retention_days': True},
            {'retention_days': 'abc'},
            {},
        ]:
            bad = client.post('/api/settings/retention', json=bad_payload)
            assert bad.status_code == 400


def test_scheduler_sync_cleanup_job_toggles_dynamically(monkeypatch):
    svc = SchedulerService(MagicMock(), MagicMock())
    monkeypatch.setattr(config, 'DATA_RETENTION_DAYS', 0)
    svc.sync_cleanup_job()
    assert svc.scheduler.get_job('cleanup_old_data') is None

    monkeypatch.setattr(config, 'DATA_RETENTION_DAYS', 30)
    svc.sync_cleanup_job()
    assert svc.scheduler.get_job('cleanup_old_data') is not None

    monkeypatch.setattr(config, 'DATA_RETENTION_DAYS', 0)
    svc.sync_cleanup_job()
    assert svc.scheduler.get_job('cleanup_old_data') is None
