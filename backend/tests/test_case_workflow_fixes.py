"""Unit regressions for closure_request result-kind pairing and unable_to_access re-assignment."""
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
    from backend.app import main, models, permissions
    return main, models, permissions


def test_closure_request_rejects_inspection_result_when_mitigation_pending(monkeypatch):
    main, models, _ = _load_modules()

    tenant_id = uuid.uuid4()
    site_id = uuid.uuid4()
    case_id = uuid.uuid4()
    inspector_id = uuid.uuid4()
    task_id = uuid.uuid4()

    @contextmanager
    def fake_tx(_tenant=None):
        yield object()

    monkeypatch.setattr(main, 'transaction', fake_tx)
    monkeypatch.setattr(main, 'resource', lambda c, tbl, rid: {'id': rid, 'site_id': site_id})
    monkeypatch.setattr(main, 'require', lambda *a, **kw: None)
    monkeypatch.setattr(main, 'command', lambda c, u, req, p, perform: perform())
    monkeypatch.setattr(
        main,
        'lock_case',
        lambda c, cid, ver: {'id': cid, 'site_id': site_id, 'status': 'mitigation_pending', 'version': ver},
    )
    monkeypatch.setattr(
        main,
        'one',
        lambda *a, **kw: {
            'id': uuid.uuid4(),
            'actor_id': inspector_id,
            'kind': 'inspection',
            'task_id': task_id,
            'payload': {'finding': 'not_observed_during_visit'},
        },
    )

    req = Request({'type': 'http', 'method': 'POST', 'path': f'/api/v1/cases/{case_id}/closure-requests', 'headers': []})
    req.state.request_id = 'req-1'
    body = models.Closure(expected_version=3, outcome='not_observed_during_visit', note='Bypass attempt')
    with pytest.raises(HTTPException) as exc:
        main.closure_request(case_id, body, req, {'id': inspector_id, 'tenant_id': tenant_id})
    assert exc.value.status_code == 409


def test_assign_allows_inspected_only_when_latest_finding_is_unable_to_access(monkeypatch):
    main, models, permissions = _load_modules()

    tenant_id = uuid.uuid4()
    site_id = uuid.uuid4()
    case_id = uuid.uuid4()
    reviewer_id = uuid.uuid4()
    inspector_id = uuid.uuid4()

    latest_result = {'kind': 'inspection', 'payload': {'finding': 'unable_to_access'}}

    @contextmanager
    def fake_tx(_tenant=None):
        yield object()

    monkeypatch.setattr(main, 'transaction', fake_tx)
    monkeypatch.setattr(main, 'resource', lambda c, tbl, rid: {'id': rid, 'site_id': site_id})
    monkeypatch.setattr(main, 'require_capability', lambda *a, **kw: None)
    monkeypatch.setattr(main, 'command', lambda c, u, req, p, perform: perform())
    monkeypatch.setattr(main, 'lock_case', lambda c, cid, ver: {'id': cid, 'site_id': site_id, 'status': 'inspected', 'version': ver})
    monkeypatch.setattr(main, 'one', lambda *a, **kw: latest_result)
    monkeypatch.setattr(main, 'new_task', lambda c, u, x, b, kind: {'case_id': x['id'], 'status': 'assigned', 'kind': kind})

    req = Request({'type': 'http', 'method': 'POST', 'path': f'/api/v1/cases/{case_id}/assign', 'headers': []})
    req.state.request_id = 'req-2'
    body = models.Assign(
        expected_version=3,
        assignee_id=inspector_id,
        due_at=datetime.now(timezone.utc) + timedelta(hours=2),
        instructions='Re-assign after locked gate.',
    )
    res = main.assign(case_id, body, req, {'id': reviewer_id, 'tenant_id': tenant_id})
    assert res['data']['status'] == 'assigned'

    # Other inspected findings must still reject direct inspection re-assignment.
    latest_result['payload'] = {'finding': 'not_observed_during_visit'}
    with pytest.raises(HTTPException) as exc:
        main.assign(case_id, body, req, {'id': reviewer_id, 'tenant_id': tenant_id})
    assert exc.value.status_code == 409

    # case_actions exposes 'assign' on inspected only when latest finding is unable_to_access.
    reviewer = {'id': str(reviewer_id), 'memberships': [{'site_id': str(site_id), 'role': 'reviewer'}]}
    assert 'assign' in permissions.case_actions(
        reviewer,
        {'site_id': str(site_id), 'status': 'inspected', 'results': [{'kind': 'inspection', 'payload': {'finding': 'unable_to_access'}}]},
    )
    assert 'assign' not in permissions.case_actions(
        reviewer,
        {'site_id': str(site_id), 'status': 'inspected', 'results': [{'kind': 'inspection', 'payload': {'finding': 'not_observed_during_visit'}}]},
    )
