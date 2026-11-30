import pytest

import config


@pytest.fixture(autouse=True)
def clean_db():
    return


def test_homepage_renders_onboarding_checklist_and_manual_popover_tour(monkeypatch):
    monkeypatch.setattr(config, 'DATABASE_URL', 'sqlite:///:memory:')
    import app as app_module

    app_module.app.config['TESTING'] = True
    client = app_module.app.test_client()
    with client.session_transaction() as sess:
        sess['authenticated'] = True

    resp = client.get('/')
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)

    assert '使用指引' in html
    assert 'onboarding-checklist-title' in html
    assert '快速上手 · 新部署配置清单' in html
    assert 'id="hub-onboarding-tour"' in html
    assert 'popover="manual"' in html
    assert 'role="dialog"' in html
    assert 'aria-labelledby="hub-tour-title"' in html

    for step_id in ('add-room', 'cookie', 'retention', 'proxy', 'filters', 'nav-links'):
        assert f'data-tour-step="{step_id}"' in html
