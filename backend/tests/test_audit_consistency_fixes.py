"""Unit regressions for backend consistency fixes: own() SQL scoping, UTC day bounds, symmetric case_links, devices cap/idempotency, and extensions request_id/safe()."""
from contextlib import contextmanager
from datetime import date, datetime, timezone
import os
from pathlib import Path
import uuid
from fastapi import HTTPException
from fastapi.testclient import TestClient
import pytest
from starlette.requests import Request


ROOT = Path(__file__).resolve().parents[2]


def _load_modules():
    os.environ.setdefault('DATABASE_URL', 'postgresql://u:p@127.0.0.1:59999/db')
    os.environ.setdefault('MEDIA_SIGNING_KEY', 'fixture-signing-key')
    from backend.app import extensions, main, models, security
    return extensions, main, models, security


def test_own_filters_operational_sites_in_sql_and_clamps_max_cursor(monkeypatch):
    _, main, _, _ = _load_modules()

    tenant_id = uuid.uuid4()
    user_id = uuid.uuid4()
    op_site = uuid.uuid4()
    admin_site = uuid.uuid4()

    # User with only tenant_admin membership returns empty page and no cursor without querying reports.
    req = Request({'type': 'http', 'method': 'GET', 'path': '/api/v1/reports', 'query_string': b'mine=true', 'headers': []})
    req.state.request_id = 'req-admin-only'
    admin_only = {'id': user_id, 'tenant_id': tenant_id, 'memberships': [{'site_id': admin_site, 'role': 'tenant_admin'}]}
    res_empty = main.own(req, mine=True, u=admin_only)
    assert res_empty['data'] == []
    assert res_empty['next_cursor'] is None
    assert res_empty['request_id'] == 'req-admin-only'

    # User with an operational role filters by operational site_ids in SQL, and clamps next_cursor at offset 10000.
    captured = {}

    @contextmanager
    def fake_tx(_tenant=None):
        yield object()

    def fake_rows(c, sql, args=()):
        captured['sql'] = sql
        captured['args'] = args
        return [{'id': uuid.uuid4(), 'site_id': op_site} for _ in range(21)]

    monkeypatch.setattr(main, 'transaction', fake_tx)
    monkeypatch.setattr(main, 'rows', fake_rows)
    monkeypatch.setattr(main, 'report_view', lambda c, u, r: {'id': r['id'], 'site_id': r['site_id']})

    mixed_user = {
        'id': user_id,
        'tenant_id': tenant_id,
        'memberships': [
            {'site_id': admin_site, 'role': 'tenant_admin'},
            {'site_id': op_site, 'role': 'reporter'},
        ],
    }
    res_p0 = main.own(req, mine=True, cursor='0', u=mixed_user)
    assert 'site_id=ANY(%s::uuid[])' in captured['sql']
    assert captured['args'][1] == [op_site]
    assert len(res_p0['data']) == 20
    assert res_p0['next_cursor'] == '20'

    res_max = main.own(req, mine=True, cursor='10000', u=mixed_user)
    assert len(res_max['data']) == 20
    assert res_max['next_cursor'] is None


def test_utc_day_bounds_standardized_across_cases_export_map_and_priority_queue(monkeypatch):
    extensions, main, _, security = _load_modules()

    start, end = security.utc_day_bounds(date(2026, 12, 12), date(2026, 12, 12))
    assert start == datetime(2026, 12, 12, 0, 0, tzinfo=timezone.utc)
    assert end == datetime(2026, 12, 13, 0, 0, tzinfo=timezone.utc)
    assert security.utc_day_bounds(None, None) == (None, None)

    captured_cases = {}
    captured_map = {}
    captured_queue = {}

    @contextmanager
    def fake_tx(_tenant=None):
        yield object()

    def fake_main_rows(c, sql, args=()):
        if 'FROM cases c JOIN reports r' in sql:
            captured_cases['sql'] = sql
            captured_cases['args'] = args
        return []

    def fake_ext_rows(c, sql, args=()):
        if 'uncertainty_m' in sql:
            captured_map['sql'] = sql
            captured_map['args'] = args
        elif 'FROM cases c JOIN reports r' in sql:
            captured_queue['sql'] = sql
            captured_queue['args'] = args
        return []

    monkeypatch.setattr(main, 'transaction', fake_tx)
    monkeypatch.setattr(main, 'require_capability', lambda *a, **kw: None)
    monkeypatch.setattr(main, 'rows', fake_main_rows)

    monkeypatch.setattr(extensions, 'transaction', fake_tx)
    monkeypatch.setattr(extensions, 'enabled', lambda *a, **kw: None)
    monkeypatch.setattr(extensions, 'rows', fake_ext_rows)

    site_id = uuid.uuid4()
    actor = {'id': uuid.uuid4(), 'tenant_id': uuid.uuid4()}
    req = Request({'type': 'http', 'method': 'GET', 'path': '/api/v1/cases', 'headers': []})
    req.state.request_id = 'req-dates'

    main.cases(req, site_id, received_from=date(2026, 12, 12), received_to=date(2026, 12, 12), u=actor)
    assert '::date' not in captured_cases['sql']
    assert 'r.received_at>=%s' in captured_cases['sql'] and 'r.received_at<%s' in captured_cases['sql']
    assert start in captured_cases['args'] and end in captured_cases['args']

    extensions.observation_map(site_id, date(2026, 12, 12), date(2026, 12, 12), req, u=actor)
    assert '::date' not in captured_map['sql']
    assert captured_map['args'] == (site_id, start, end)

    extensions.priority_queue(site_id, received_from=date(2026, 12, 12), received_to=date(2026, 12, 12), request=req, u=actor)
    assert '::date' not in captured_queue['sql']
    assert start in captured_queue['args'] and end in captured_queue['args']


def test_link_related_bumps_both_case_versions_and_migrations_define_canonical_index(monkeypatch):
    extensions, _, _, _ = _load_modules()

    tenant_id = uuid.uuid4()
    site_id = uuid.uuid4()
    user_id = uuid.uuid4()
    case_a = uuid.uuid4()
    case_b = uuid.uuid4()

    updated_versions = {}
    recorded_events = []

    class FakeConn:
        def execute(self, sql, args=()):
            if sql.startswith('UPDATE cases SET version=%s'):
                updated_versions[str(args[1])] = args[0]

    @contextmanager
    def fake_tx(_tenant=None):
        yield FakeConn()

    monkeypatch.setattr(extensions, 'transaction', fake_tx)
    monkeypatch.setattr(extensions, 'resource', lambda c, tbl, cid: {'id': cid, 'site_id': site_id})
    monkeypatch.setattr(extensions, 'enabled', lambda *a, **kw: None)
    monkeypatch.setattr(extensions, 'command', lambda c, u, req, p, perform: perform())
    monkeypatch.setattr(
        extensions,
        'rows',
        lambda c, sql, args=(): [
            {'id': case_a, 'site_id': site_id, 'version': 2, 'primary_report_id': uuid.uuid4()},
            {'id': case_b, 'site_id': site_id, 'version': 5, 'primary_report_id': uuid.uuid4()},
        ],
    )
    monkeypatch.setattr(extensions, 'candidates', lambda c, cur: [{'id': case_b}])
    monkeypatch.setattr(extensions, 'one', lambda *a, **kw: None)
    monkeypatch.setattr(extensions, 'event', lambda c, u, case, kind, payload: recorded_events.append((str(case['id']), kind, case['version'], payload)))

    req = Request({'type': 'http', 'method': 'POST', 'path': f'/api/v1/cases/{case_a}/related', 'headers': []})
    req.state.request_id = 'req-link'
    body = extensions.LinkRequest(related_case_id=case_b, expected_version=2, reason='Adjacent synthetic reports')
    res = extensions.link_related(case_a, body, req, {'id': user_id, 'tenant_id': tenant_id})

    assert res['request_id'] == 'req-link'
    assert res['data']['case_version'] == 3
    assert res['data']['related_case_version'] == 6
    assert updated_versions == {str(case_a): 3, str(case_b): 6}
    assert [(cid, ver) for cid, _, ver, _ in recorded_events] == [(str(case_a), 3), (str(case_b), 6)]

    # Self-linking is rejected early.
    self_body = extensions.LinkRequest(related_case_id=case_a, expected_version=2, reason='Self link')
    with pytest.raises(HTTPException) as exc:
        extensions.link_related(case_a, self_body, req, {'id': user_id, 'tenant_id': tenant_id})
    assert exc.value.status_code == 422

    # Verify canonical LEAST/GREATEST unique index exists in both migration trees.
    for path in [
        ROOT / 'migrations/20261206131727_remaining_product.sql',
        ROOT / 'migrations/20261212000000_case_links_canonical_unique.sql',
        ROOT / 'supabase/migrations/20261206131727_remaining_product.sql',
        ROOT / 'supabase/migrations/20261212000000_case_links_canonical_unique.sql',
    ]:
        sql_text = path.read_text(encoding='utf-8')
        assert 'LEAST(case_id,related_case_id),GREATEST(case_id,related_case_id)' in sql_text


def test_devices_requires_idempotency_and_caps_active_devices_per_user(monkeypatch):
    _, main, _, security = _load_modules()

    tenant_id = uuid.uuid4()
    site_id = uuid.uuid4()
    user_id = uuid.uuid4()
    reporter = {'id': user_id, 'tenant_id': tenant_id, 'memberships': [{'site_id': site_id, 'role': 'reporter'}]}

    sync_store = {}

    class FakeCursor:
        def __init__(self, row):
            self._row = row

        def fetchone(self):
            return self._row

    class FakeConn:
        def execute(self, sql, args=()):
            if 'FROM sync_operations' in sql:
                return FakeCursor(sync_store.get(args))
            if 'INSERT INTO sync_operations' in sql:
                t, a, route, op_id, p_hash, resp = args
                sync_store[(t, a, route, op_id)] = {'payload_hash': p_hash, 'response': resp.obj}
            return FakeCursor(None)

    @contextmanager
    def fake_tx(_tenant=None):
        yield FakeConn()

    monkeypatch.setattr(main, 'transaction', fake_tx)

    # Missing Idempotency-Key returns 422 for operational users (after 403 capability check).
    req_no_key = Request({'type': 'http', 'method': 'POST', 'path': '/api/v1/devices', 'headers': []})
    req_no_key.state.request_id = 'req-dev-1'
    monkeypatch.setattr(main, 'one', lambda *a, **kw: None)
    with pytest.raises(HTTPException) as exc:
        main.device(req_no_key, reporter)
    assert exc.value.status_code == 422

    # Non-operational user still fails with 403 even without Idempotency-Key.
    admin_only = {'id': user_id, 'tenant_id': tenant_id, 'memberships': [{'site_id': site_id, 'role': 'tenant_admin'}]}
    with pytest.raises(HTTPException) as exc403:
        main.device(req_no_key, admin_only)
    assert exc403.value.status_code == 403

    # Hitting MAX_USER_DEVICES returns 422.
    key = str(uuid.uuid4())
    req_with_key = Request({
        'type': 'http',
        'method': 'POST',
        'path': '/api/v1/devices',
        'headers': [(b'idempotency-key', key.encode('ascii'))],
    })
    req_with_key.state.request_id = 'req-dev-2'

    active_devices = [main.MAX_USER_DEVICES]
    monkeypatch.setattr(main, 'one', lambda c, sql, args=(): {'n': active_devices[0]} if 'FROM devices' in sql else None)
    with pytest.raises(HTTPException) as exc_cap:
        main.device(req_with_key, reporter)
    assert exc_cap.value.status_code == 422

    # Below cap succeeds, returns envelope with request_id, and replays idempotently.
    active_devices[0] = 0
    res1 = main.device(req_with_key, reporter)
    assert res1['request_id'] == 'req-dev-2'
    assert res1['data']['offline_hours'] == 24
    uuid.UUID(res1['data']['device_id'])

    # Replay with same key returns the exact same device_id even if device count later hits cap.
    active_devices[0] = main.MAX_USER_DEVICES
    res2 = main.device(req_with_key, reporter)
    assert res2['data'] == res1['data']
    assert security.one is not None


def test_extensions_routes_include_request_id_and_safe_json(monkeypatch):
    extensions, main, _, _ = _load_modules()

    site_id = uuid.uuid4()
    case_id = uuid.uuid4()
    export_id = uuid.uuid4()
    user_id = uuid.uuid4()
    tenant_id = uuid.uuid4()
    now = datetime.now(timezone.utc)

    @contextmanager
    def fake_tx(_tenant=None):
        yield object()

    monkeypatch.setattr(extensions, 'transaction', fake_tx)
    monkeypatch.setattr(extensions, 'enabled', lambda *a, **kw: None)
    monkeypatch.setattr(extensions, 'export_access', lambda *a, **kw: None)
    monkeypatch.setattr(extensions, 'audit', lambda *a, **kw: None)
    monkeypatch.setattr(extensions, 'candidates', lambda *a, **kw: [])
    monkeypatch.setattr(extensions, 'priority_context', lambda c, case, as_of: {'band': 'needs_review', 'as_of': as_of})

    def fake_resource(c, tbl, rid):
        if tbl == 'private_exports':
            return {
                'id': rid,
                'site_id': site_id,
                'actor_id': user_id,
                'expires_at': now.replace(year=now.year + 1),
                'created_at': now,
                'snapshot': [],
            }
        return {'id': rid, 'site_id': site_id, 'primary_report_id': uuid.uuid4(), 'status': 'received', 'version': 1}

    monkeypatch.setattr(extensions, 'resource', fake_resource)
    monkeypatch.setattr(extensions, 'rows', lambda *a, **kw: [])

    main.app.dependency_overrides[extensions.actor] = lambda: {'id': user_id, 'tenant_id': tenant_id, 'memberships': []}
    try:
        client = TestClient(main.app)
        for path in [
            '/api/v1/public/config',
            f'/api/v1/exports?site_id={site_id}',
            f'/api/v1/exports/{export_id}',
            f'/api/v1/sites/{site_id}/map?received_from=2026-12-12&received_to=2026-12-12',
            f'/api/v1/cases/{case_id}/related',
            f'/api/v1/cases/{case_id}/priority',
            f'/api/v1/cases/{case_id}/visual-cues',
            f'/api/v1/sites/{site_id}/priority-queue',
        ]:
            resp = client.get(path)
            assert resp.status_code == 200, (path, resp.text)
            body = resp.json()
            assert body['request_id'] == resp.headers['X-Request-ID']
    finally:
        main.app.dependency_overrides.clear()
