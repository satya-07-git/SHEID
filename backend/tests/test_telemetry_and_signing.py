import time
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend.app import security
from backend.app.main import app


def test_verify_url_accepts_previous_signing_key_during_rotation(monkeypatch):
    old_key = b'old-signing-key-for-rotation'
    new_key = b'new-signing-key-for-rotation'
    monkeypatch.setattr(security, 'KEY', new_key)
    monkeypatch.setattr(security, 'PREVIOUS_KEY', old_key)

    media = {'id': 'm-1'}
    user = {'id': 'u-1'}
    expiry = int(time.time()) + 120
    old_sig = security.signature(media['id'], user['id'], expiry, 'original', old_key)
    req = SimpleNamespace(query_params={'expires': str(expiry), 'signature': old_sig})

    security.verify_url(req, media, user, 'original')

    bad_req = SimpleNamespace(query_params={'expires': str(expiry), 'signature': '0' * 64})
    with pytest.raises(HTTPException) as exc:
        security.verify_url(bad_req, media, user, 'original')
    assert exc.value.status_code == 403


def test_csp_report_and_client_error_endpoints():
    client = TestClient(app)

    r1 = client.post(
        '/api/v1/security/csp-report',
        json={'csp-report': {'blocked-uri': 'https://evil.example/x.js', 'violated-directive': 'script-src'}},
    )
    assert r1.status_code == 204
    assert 'Cross-Origin-Opener-Policy' in r1.headers
    assert 'report-uri /api/v1/security/csp-report' in r1.headers.get('Content-Security-Policy', '')

    r2 = client.post(
        '/api/v1/telemetry/client-error',
        json={'kind': 'unhandledrejection', 'message': 'NetworkError', 'route': '/app/report?token=secret'},
    )
    assert r2.status_code == 204

    oversized = client.post('/api/v1/telemetry/client-error', content=b'x' * 9000)
    assert oversized.status_code == 413
