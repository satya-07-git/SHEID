"""Unit regression for AAL2 enforcement on sensitive GET routes when MFA is enrolled."""
from contextlib import contextmanager
import os
import time
import uuid
from fastapi import HTTPException
import pytest
from starlette.requests import Request


def _load_security():
    os.environ.setdefault('DATABASE_URL', 'postgresql://u:p@127.0.0.1:59999/db')
    os.environ.setdefault('MEDIA_SIGNING_KEY', 'fixture-signing-key')
    from backend.app import security, supabase_auth
    return security, supabase_auth


def test_enrolled_mfa_blocks_sensitive_get_routes_at_aal1_but_allows_session_and_aal2(monkeypatch):
    security, supabase_auth = _load_security()

    user_id = uuid.uuid4()
    tenant_id = uuid.uuid4()
    session_id = uuid.uuid4()
    auth_user_id = uuid.uuid4()

    @contextmanager
    def fake_tx(_tenant=None):
        class FakeConn:
            def execute(self, *a, **kw):
                return None

        yield FakeConn()

    def fake_one(_c, sql, _args=()):
        if 'identity_session_active' in sql:
            return {'active': True}
        if 'FROM users' in sql:
            return {'id': user_id, 'tenant_id': tenant_id}
        return None

    monkeypatch.setattr(supabase_auth, 'AUTH_MODE', 'supabase')
    monkeypatch.setattr(security, 'transaction', fake_tx)
    monkeypatch.setattr(security, 'one', fake_one)
    monkeypatch.setattr(security, 'rows', lambda *a, **kw: [])

    def call_actor(method, path, aal):
        monkeypatch.setattr(
            supabase_auth,
            'verified_identity',
            lambda _tok: {
                'user_id': auth_user_id,
                'session_id': session_id,
                'expires': int(time.time()) + 300,
                'email': 'u@example.test',
                'aal': aal,
                'mfa_enrolled': True,
            },
        )
        req = Request({'type': 'http', 'method': method, 'path': path, 'headers': [(b'authorization', b'Bearer tok')]})
        return security.actor(req)

    # /api/v1/session is allowed at aal1 so the UI can prompt for TOTP verification.
    assert call_actor('GET', '/api/v1/session', 'aal1')['id'] == user_id

    # Sensitive operational GETs are blocked at aal1 and allowed at aal2.
    for path in ['/api/v1/reports', '/api/v1/cases', '/api/v1/access', '/api/v1/exports/123']:
        with pytest.raises(HTTPException) as exc:
            call_actor('GET', path, 'aal1')
        assert exc.value.status_code == 403
        assert call_actor('GET', path, 'aal2')['id'] == user_id
