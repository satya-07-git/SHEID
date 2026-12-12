import json
import math
import uuid
from contextlib import contextmanager
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException

from backend.app import security

if not hasattr(security, 'authorized_transaction'):
    @contextmanager
    def _dummy_authorized_transaction(u):
        yield None

    security.authorized_transaction = _dummy_authorized_transaction

from backend.app import geofence
from backend.app.models import Explain


def test_validate_overpass_url_rules(monkeypatch):
    monkeypatch.delenv('SHIELD_LOCAL_DEMO', raising=False)
    monkeypatch.delenv('SHIELD_ALLOW_LOCAL_OVERPASS', raising=False)

    assert geofence.validate_overpass_url('https://overpass-api.de/api/interpreter') == 'https://overpass-api.de/api/interpreter'

    for bad in (
        'http://overpass-api.de/api/interpreter',
        'https://user:pass@overpass-api.de/api/interpreter',
        'https://overpass-api.de/api/interpreter?foo=bar',
        'https://overpass-api.de/api/interpreter#frag',
        'https://127.0.0.1/api/interpreter',
        'https://localhost/api/interpreter',
        'https://169.254.169.254/latest/meta-data',
        'https://10.0.0.5/api/interpreter',
        'https://[::1]/api/interpreter',
        'https://metadata.google.internal/api',
    ):
        with pytest.raises(ValueError):
            geofence.validate_overpass_url(bad)

    monkeypatch.setenv('SHIELD_ALLOW_LOCAL_OVERPASS', '1')
    assert geofence.validate_overpass_url('http://127.0.0.1:8080/api/interpreter') == 'http://127.0.0.1:8080/api/interpreter'


def test_overpass_client_disables_redirects():
    assert geofence.OVERPASS_HTTP_CLIENT.follow_redirects is False


class _FakeCursor:
    def __init__(self):
        self.executed = []

    def execute(self, sql, params=None):
        self.executed.append((sql, params))


def _make_request():
    return SimpleNamespace(
        headers={'idempotency-key': str(uuid.uuid4())},
        url=SimpleNamespace(path='/api/v1/sites/00000000-0000-0000-0000-000000000001/sensitive-places/import-osm'),
        state=SimpleNamespace(request_id='req-1'),
    )


def _setup_geofence_mocks(monkeypatch, handler):
    geofence._OSM_IMPORT_COOLDOWN.clear()
    cursor = _FakeCursor()

    @contextmanager
    def fake_tx(u):
        yield cursor

    monkeypatch.setattr(geofence, 'authorized_transaction', fake_tx)
    monkeypatch.setattr(geofence, '_require_geofence_admin', lambda c, u, sid, lock_mode=None: None)
    monkeypatch.setattr(geofence, 'command_replay', lambda c, u, req, body: None)
    monkeypatch.setattr(geofence, 'list_sensitive_places', lambda c, sid: [])

    inserted_coords = []

    def fake_one(c, sql, params=None):
        if 'FROM audit_events' in sql:
            return None
        if 'ST_YMin' in sql:
            return {
                's': 22.0, 'w': 85.0, 'n': 22.2, 'e': 85.2,
                'boundary_updated_at': '2026-12-12T00:00:00Z',
                'boundary_hash': 'abc',
            }
        if 'boundary_hash' in sql:
            return {'boundary_updated_at': '2026-12-12T00:00:00Z', 'boundary_hash': 'abc'}
        if 'INSERT INTO sensitive_places' in sql:
            inserted_coords.append((params[5], params[6]))
            return {'id': params[0]}
        return None

    monkeypatch.setattr(geofence, 'one', fake_one)
    monkeypatch.setattr(geofence, 'command', lambda c, u, req, body, perform: perform())

    client = httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False)
    monkeypatch.setattr(geofence, 'OVERPASS_HTTP_CLIENT', client)
    return inserted_coords


def test_import_osm_rejects_redirect_and_oversized_response(monkeypatch):
    site_id = uuid.UUID('00000000-0000-0000-0000-000000000001')
    user = {'id': uuid.uuid4(), 'tenant_id': uuid.uuid4()}

    _setup_geofence_mocks(monkeypatch, lambda req: httpx.Response(302, headers={'Location': 'http://127.0.0.1/secret'}))
    with pytest.raises(HTTPException) as exc:
        geofence.import_osm_sensitive_places(site_id, Explain(reason='test'), _make_request(), user)
    assert exc.value.status_code == 503

    _setup_geofence_mocks(monkeypatch, lambda req: httpx.Response(200, content=b'x' * (geofence.MAX_OVERPASS_BYTES + 1)))
    with pytest.raises(HTTPException) as exc2:
        geofence.import_osm_sensitive_places(site_id, Explain(reason='test'), _make_request(), user)
    assert exc2.value.status_code == 502


def test_import_osm_filters_nonfinite_and_out_of_bounds_coords_and_enforces_cooldown(monkeypatch):
    site_id = uuid.UUID('00000000-0000-0000-0000-000000000001')
    user = {'id': uuid.uuid4(), 'tenant_id': uuid.uuid4()}
    payload = {
        'elements': [
            {'type': 'node', 'id': 1, 'lat': 22.1, 'lon': 85.3, 'tags': {'amenity': 'school', 'name': 'Valid School'}},
            {'type': 'node', 'id': 2, 'lat': 95.0, 'lon': 85.3, 'tags': {'amenity': 'school', 'name': 'Bad Lat'}},
            {'type': 'node', 'id': 3, 'lat': 22.1, 'lon': -185.0, 'tags': {'amenity': 'clinic', 'name': 'Bad Lon'}},
            {'type': 'node', 'id': 4, 'lat': True, 'lon': 85.3, 'tags': {'amenity': 'clinic', 'name': 'Bool Lat'}},
        ]
    }
    raw = json.dumps(payload).replace('95.0', '95.0')
    inserted = _setup_geofence_mocks(monkeypatch, lambda req: httpx.Response(200, content=raw.encode('utf-8')))

    res = geofence.import_osm_sensitive_places(site_id, Explain(reason='test'), _make_request(), user)
    assert res['data']['imported'] == 1
    assert inserted == [(85.3, 22.1)]

    # Immediate repeat within cooldown window must be rejected with 429
    with pytest.raises(HTTPException) as exc:
        geofence.import_osm_sensitive_places(site_id, Explain(reason='test'), _make_request(), user)
    assert exc.value.status_code == 429


def test_import_osm_filters_nan_inf_coords(monkeypatch):
    site_id = uuid.UUID('00000000-0000-0000-0000-000000000002')
    user = {'id': uuid.uuid4(), 'tenant_id': uuid.uuid4()}
    raw = '{"elements":[{"type":"node","id":1,"lat":NaN,"lon":85.3,"tags":{"amenity":"school"}},{"type":"node","id":2,"lat":22.1,"lon":Infinity,"tags":{"amenity":"school"}}]}'
    inserted = _setup_geofence_mocks(monkeypatch, lambda req: httpx.Response(200, content=raw.encode('utf-8')))

    res = geofence.import_osm_sensitive_places(site_id, Explain(reason='test'), _make_request(), user)
    assert res['data']['imported'] == 0
    assert inserted == []
