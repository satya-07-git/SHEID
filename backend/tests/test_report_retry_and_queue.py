"""Unit regressions for report retry after config publish and priority queue late-commit detection."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import os
import uuid
from fastapi import HTTPException
import pytest
from starlette.requests import Request


def _load_modules():
    os.environ.setdefault('DATABASE_URL', 'postgresql://u:p@127.0.0.1:59999/db')
    os.environ.setdefault('MEDIA_SIGNING_KEY', 'fixture-signing-key')
    from backend.app import extensions, main, models, security
    return extensions, main, models, security


def test_create_report_retry_succeeds_even_if_category_is_later_retired(monkeypatch):
    _, main, models, security = _load_modules()

    tenant_id = uuid.uuid4()
    site_id = uuid.uuid4()
    user_id = uuid.uuid4()
    client_report_id = uuid.uuid4()
    report_id = uuid.uuid4()
    case_id = uuid.uuid4()
    received_at = datetime.now(timezone.utc)

    body = models.Report(
        client_report_id=client_report_id,
        site_id=site_id,
        category='retired_cat',
        observed_at=received_at,
        landmark_text='Synthetic retry test',
    )
    payload = body.model_dump(mode='json')
    payload.pop('config_revision', None)
    expected_hash = security.digest(payload)

    class FakeConn:
        def execute(self, *args, **kwargs):
            return None

    @contextmanager
    def fake_tx(_tenant=None):
        yield FakeConn()

    monkeypatch.setattr(main, 'transaction', fake_tx)
    monkeypatch.setattr(main, 'require_capability', lambda *a, **kw: None)
    monkeypatch.setattr(main, 'command', lambda c, u, req, p, perform: perform())
    monkeypatch.setattr(
        main,
        'one',
        lambda c, sql, args=(): {
            'id': report_id,
            'reporter_id': user_id,
            'payload_hash': expected_hash,
            'received_at': received_at,
            'version': 1,
            'config_revision': 1,
        },
    )
    monkeypatch.setattr(main, 'report_view', lambda c, u, old: {'case_id': case_id, 'case_status': 'received'})
    monkeypatch.setattr(
        main,
        'validate_choice',
        lambda *a, **kw: (_ for _ in ()).throw(HTTPException(422, 'Retired category')),
    )

    req = Request({'type': 'http', 'method': 'POST', 'path': '/api/v1/reports', 'headers': []})
    req.state.request_id = 'req-1'
    res = main.create(body, req, {'id': user_id, 'tenant_id': tenant_id})
    assert res['data']['report_id'] == str(report_id)
    assert res['data']['case_id'] == str(case_id)


def test_priority_queue_page2_allows_post_as_of_reports_but_rejects_late_committing_prefix(monkeypatch):
    extensions, _, _, _ = _load_modules()

    site_id = uuid.uuid4()
    tenant_id = uuid.uuid4()
    user_id = uuid.uuid4()
    as_of = datetime.now(timezone.utc) - timedelta(seconds=10)
    base_time = as_of - timedelta(minutes=5)

    cases = [
        {
            'id': uuid.uuid4(),
            'primary_report_id': uuid.uuid4(),
            'site_id': site_id,
            'status': 'received',
            'visual_relevance': None,
            'landmark_text': f'Case {i}',
            'category': 'dust_event',
            'observed_at': base_time + timedelta(seconds=i),
            'received_at': base_time + timedelta(seconds=i),
            'config_revision': 1,
        }
        for i in range(25)
    ]

    @contextmanager
    def fake_tx(_tenant=None):
        yield object()

    monkeypatch.setattr(extensions, 'transaction', fake_tx)
    monkeypatch.setattr(extensions, 'enabled', lambda *a, **kw: None)
    monkeypatch.setattr(extensions, 'one', lambda *a, **kw: {'changed': False})
    monkeypatch.setattr(extensions, 'configuration', lambda *a, **kw: {'configuration': {'categories': [{'code': 'dust_event', 'label': 'Dust'}]}})
    monkeypatch.setattr(
        extensions,
        'priority_context',
        lambda c, item, ts: {'override_band': None, 'band': 'needs_review', 'score': None, 'lower': 20, 'upper': 50},
    )

    def fake_rows(c, sql, args=()):
        if 'FROM cases c' in sql:
            return [dict(x) for x in cases]
        return []

    monkeypatch.setattr(extensions, 'rows', fake_rows)
    actor = {'id': user_id, 'tenant_id': tenant_id}

    page1 = extensions.priority_queue(site_id, u=actor)
    assert len(page1['data']) == 20
    cursor_id = uuid.UUID(page1['next_cursor'])

    # Normal page 2 succeeds when no pre-as_of row shifted the prefix.
    page2 = extensions.priority_queue(site_id, cursor=cursor_id, as_of=as_of, u=actor)
    assert len(page2['data']) == 5

    # Simulate a late-committing report (received_at <= as_of) that sorts before cursor_id.
    cases.insert(
        0,
        {
            'id': uuid.uuid4(),
            'primary_report_id': uuid.uuid4(),
            'site_id': site_id,
            'status': 'received',
            'visual_relevance': None,
            'landmark_text': 'Late commit',
            'category': 'dust_event',
            'observed_at': base_time - timedelta(seconds=1),
            'received_at': base_time - timedelta(seconds=1),
            'config_revision': 1,
        },
    )
    with pytest.raises(HTTPException) as exc:
        extensions.priority_queue(site_id, cursor=cursor_id, as_of=as_of, u=actor)
    assert exc.value.status_code == 409
