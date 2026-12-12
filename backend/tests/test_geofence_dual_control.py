import uuid
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from backend.app import security

if not hasattr(security, 'authorized_transaction'):
    @contextmanager
    def _dummy_authorized_transaction(u):
        yield None

    security.authorized_transaction = _dummy_authorized_transaction

from backend.app import geofence
from backend.app.models import Explain


def _req():
    return SimpleNamespace(
        headers={'idempotency-key': str(uuid.uuid4())},
        url=SimpleNamespace(path='/api/v1/sites/test'),
        state=SimpleNamespace(request_id='req-1'),
    )


class _Cursor:
    def __init__(self):
        self.executed = []

    def execute(self, sql, params=None):
        self.executed.append((sql, params))


def test_sensitive_place_create_rejects_verified_true():
    with pytest.raises(ValidationError):
        geofence.SensitivePlaceCreate(
            name='School',
            kind='school',
            longitude=85.3,
            latitude=22.1,
            source='Field survey',
            verified=True,
            reason='Add school',
        )
    ok = geofence.SensitivePlaceCreate(
        name='School',
        kind='school',
        longitude=85.3,
        latitude=22.1,
        source='Field survey',
        reason='Add school',
    )
    assert ok.verified is False


def test_verify_sensitive_place_blocks_self_and_allows_second_actor(monkeypatch):
    site_id = uuid.uuid4()
    place_id = uuid.uuid4()
    creator_id = uuid.uuid4()
    verifier_id = uuid.uuid4()
    tenant_id = uuid.uuid4()
    cur = _Cursor()

    @contextmanager
    def fake_tx(u):
        yield cur

    monkeypatch.setattr(geofence, 'authorized_transaction', fake_tx)
    monkeypatch.setattr(geofence, '_require_geofence_approver', lambda c, u, sid: None)
    monkeypatch.setattr(geofence, 'command', lambda c, u, req, body, perform: perform())

    state = {'verified': False}

    def fake_one(c, sql, params=None):
        if 'SELECT id, actor_id, verified FROM sensitive_places' in sql:
            return {'id': place_id, 'actor_id': creator_id, 'verified': state['verified']}
        if 'FROM sensitive_places WHERE id=%s' in sql:
            return {'id': str(place_id), 'verified': True}
        return None

    monkeypatch.setattr(geofence, 'one', fake_one)

    with pytest.raises(HTTPException) as exc:
        geofence.verify_sensitive_place(site_id, place_id, Explain(reason='verify'), _req(), {'id': creator_id, 'tenant_id': tenant_id})
    assert exc.value.status_code == 403

    res = geofence.verify_sensitive_place(site_id, place_id, Explain(reason='verify'), _req(), {'id': verifier_id, 'tenant_id': tenant_id})
    assert res['data']['verified'] is True


def test_boundary_requires_proposal_and_different_approver(monkeypatch):
    site_id = uuid.uuid4()
    proposer_id = uuid.uuid4()
    approver_id = uuid.uuid4()
    tenant_id = uuid.uuid4()
    cur = _Cursor()

    with pytest.raises(HTTPException) as direct_exc:
        geofence.update_boundary(
            site_id,
            geofence.SiteBoundaryUpdate(boundary_geojson=None, buffer_m=500, boundary_source='test', reason='direct'),
            _req(),
            {'id': proposer_id, 'tenant_id': tenant_id},
        )
    assert direct_exc.value.status_code == 403

    @contextmanager
    def fake_tx(u):
        yield cur

    monkeypatch.setattr(geofence, 'authorized_transaction', fake_tx)
    monkeypatch.setattr(geofence, '_require_geofence_admin', lambda c, u, sid: None)
    monkeypatch.setattr(geofence, '_require_geofence_approver', lambda c, u, sid: None)
    monkeypatch.setattr(geofence, 'command', lambda c, u, req, body, perform: perform())
    monkeypatch.setattr(geofence, 'site_geofence_summary', lambda c, sid: {'has_boundary': True, 'buffer_m': 500})

    stored = {}

    def fake_one(c, sql, params=None):
        if 'ST_IsValid' in sql:
            return {'ok': True}
        if 'FROM sync_operations' in sql:
            return stored.get('row')
        return None

    monkeypatch.setattr(geofence, 'one', fake_one)

    proposal = geofence.propose_boundary(
        site_id,
        geofence.SiteBoundaryUpdate(
            boundary_geojson=geofence.DEMO_CORRIDOR_POLYGON,
            buffer_m=500,
            boundary_source='Survey',
            reason='propose boundary',
        ),
        _req(),
        {'id': proposer_id, 'tenant_id': tenant_id},
    )['data']
    stored['row'] = {'actor_id': proposer_id, 'response': proposal}
    pid = uuid.UUID(proposal['proposal_id'])

    with pytest.raises(HTTPException) as self_exc:
        geofence.approve_boundary(site_id, pid, Explain(reason='self approve'), _req(), {'id': proposer_id, 'tenant_id': tenant_id})
    assert self_exc.value.status_code == 403

    approved = geofence.approve_boundary(site_id, pid, Explain(reason='approve'), _req(), {'id': approver_id, 'tenant_id': tenant_id})
    assert approved['data']['status'] == 'approved'


def test_delete_verified_place_requires_settings_approve(monkeypatch):
    site_id = uuid.uuid4()
    place_id = uuid.uuid4()
    admin_id = uuid.uuid4()
    tenant_id = uuid.uuid4()
    cur = _Cursor()

    @contextmanager
    def fake_tx(u):
        yield cur

    monkeypatch.setattr(geofence, 'authorized_transaction', fake_tx)
    monkeypatch.setattr(geofence, '_require_geofence_admin', lambda c, u, sid: None)
    monkeypatch.setattr(geofence, 'one', lambda c, sql, params=None: {'id': place_id, 'actor_id': admin_id, 'verified': True})
    monkeypatch.setattr(geofence, 'permits', lambda u, sid, cap: False)

    with pytest.raises(HTTPException) as exc:
        geofence.delete_sensitive_place(site_id, place_id, _req(), {'id': admin_id, 'tenant_id': tenant_id})
    assert exc.value.status_code == 403
