"""Unit regressions for CodeRabbit findings on 7ef3efa..6039545: close() no-op task update and resolve_tz()."""
import os
import uuid
from fastapi import HTTPException
import pytest
from starlette.requests import Request


def _load_modules():
    os.environ.setdefault('DATABASE_URL', 'postgresql://u:p@127.0.0.1:59999/db')
    os.environ.setdefault('MEDIA_SIGNING_KEY', 'fixture-signing-key')
    from backend.app import extensions, main, models
    return extensions, main, models


def test_close_rejects_noop_task_update_with_409(monkeypatch):
    _, main, models = _load_modules()

    case_id = uuid.uuid4()
    task_id = uuid.uuid4()
    reviewer_id = uuid.uuid4()
    actor_id = uuid.uuid4()
    advanced = []

    def fake_case_command(_id, _body, _request, _u, run):
        return run(object(), {'id': case_id, 'status': 'closure_review', 'proof_actor_id': actor_id, 'closure_outcome': 'action_recorded'})

    def fake_one(_c, sql, _args=()):
        if 'SELECT task_id FROM results' in sql:
            return {'task_id': task_id}
        if 'UPDATE tasks' in sql:
            return None
        return None

    monkeypatch.setattr(main, 'case_command', fake_case_command)
    monkeypatch.setattr(main, 'one', fake_one)
    monkeypatch.setattr(main, 'advance', lambda *a, **kw: advanced.append(True))

    req = Request({'type': 'http', 'method': 'POST', 'path': f'/api/v1/cases/{case_id}/closure-decision', 'headers': []})
    body = models.Decision(expected_version=2, decision='approve', reason='Approve attempt on non-submitted task')
    with pytest.raises(HTTPException) as exc:
        main.close(case_id, body, req, {'id': reviewer_id})
    assert exc.value.status_code == 409
    assert advanced == []


def test_resolve_tz_catches_value_and_os_errors(monkeypatch):
    extensions, _, _ = _load_modules()

    for bad_tz in ['../etc/passwd', '/etc/localtime', 'bad\x00tz', 'Not/A_Real_Zone']:
        with pytest.raises(HTTPException) as exc:
            extensions.resolve_tz(bad_tz)
        assert exc.value.status_code == 422

    monkeypatch.setenv('SHIELD_TIMEZONE', '../invalid')
    assert extensions.resolve_tz(None) is not None
