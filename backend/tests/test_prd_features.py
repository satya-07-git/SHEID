import csv
import hashlib
import random
import uuid
from datetime import datetime, timezone, timedelta
from io import BytesIO, StringIO
from PIL import Image
import psycopg
import pytest
from backend.app.db import transaction, one
from backend.app.triage import score_priority_components, BOUNDARY_NOTICE
from backend.tests.test_m0 import (
    DATA,
    SITE,
    TENANT,
    USER,
    admin,
    login,
    media,
    post,
    process_media,
    report,
)

SITE_B = uuid.uuid5(uuid.NAMESPACE_URL, 'shield-demo/Demo corridor B')


def gps_report(client=None, *, site_id=SITE, lon=85.3900, lat=22.0259, observed_at=None, landmark='Synthetic GPS corridor point', description='Synthetic dust observation'):
    c = client or login('reporter')
    cid = str(uuid.uuid4())
    obs = (observed_at or datetime.now(timezone.utc)).isoformat()
    payload = {
        'client_report_id': cid,
        'site_id': str(site_id),
        'category': 'dust_event',
        'observed_at': obs,
        'location': {'longitude': lon, 'latitude': lat, 'accuracy_m': 12.0, 'source': 'device_gps'},
        'landmark_text': landmark,
        'description': description,
        'schema_version': 1,
        'privacy_notice_version': 'demo-1',
    }
    res = post(c, '/reports', payload, status=201)
    return c, payload, res


def test_priority_prd_worked_example_and_unknown_intervals():
    # PRD Section 9 worked example: V=1, N=.8 (100m), R=.667 (3 independent), A=.5 (12h), C=0 -> 71
    p = score_priority_components(
        visual_relevance='relevant',
        has_location=True,
        nearest_sensitive_m=100.0,
        nearest_place_name='Synthetic School',
        independent_recent_count=3,
        hours_since_received=12.0,
        has_field_observation=False,
        has_independent_link=False,
    )
    assert p['score'] == 71
    assert p['score_min'] == 71
    assert p['score_max'] == 71
    assert p['band'] == 'inspect_first'
    assert p['needs_review'] is False

    # Unreviewed visual relevance -> Needs review with interval
    unrev = score_priority_components(
        visual_relevance=None,
        has_location=True,
        nearest_sensitive_m=100.0,
        nearest_place_name='Synthetic School',
        independent_recent_count=1,
        hours_since_received=0.0,
        has_field_observation=False,
        has_independent_link=False,
    )
    assert unrev['needs_review'] is True
    assert unrev['score'] is None
    assert unrev['band'] == 'needs_review'
    assert unrev['score_min'] == 20
    assert unrev['score_max'] == 50
    assert unrev['components']['V']['status'] == 'unknown'

    # Missing sensitive-place data keeps N as unknown interval [0..25]
    missing_sp = score_priority_components(
        visual_relevance='uncertain',
        has_location=True,
        nearest_sensitive_m=None,
        nearest_place_name=None,
        independent_recent_count=1,
        hours_since_received=0.0,
        has_field_observation=False,
        has_independent_link=False,
    )
    assert missing_sp['needs_review'] is False
    assert missing_sp['score'] is None
    assert missing_sp['score_min'] == 15
    assert missing_sp['score_max'] == 40
    assert missing_sp['components']['N']['status'] == 'unknown'


def test_priority_db_independent_count_and_override():
    rep1 = login('reporter')
    rep2 = login('reporter2')
    rv = login('reviewer')
    now = datetime.now(timezone.utc) - timedelta(days=random.randint(3, 300))
    # Two reports from the SAME reporter within 250m should count as 1 independent reporter.
    _, _, r1 = gps_report(rep1, lon=85.3900, lat=22.0259, observed_at=now, landmark='Near demo school 1')
    _, _, _ = gps_report(rep1, lon=85.3902, lat=22.0259, observed_at=now, landmark='Same reporter repeat')
    v1 = post(rv, f"/cases/{r1['case_id']}/review", {'expected_version': 1, 'decision': 'accept_for_inspection', 'visual_relevance': 'relevant', 'note': 'Visual cue checked.'})
    d1 = rv.get(f"/api/v1/cases/{r1['case_id']}").json()['data']
    assert d1['priority']['components']['R']['value'] == 0.0
    assert d1['priority']['components']['N']['status'] == 'known'
    assert d1['priority']['score'] is not None

    # A second distinct reporter within 250m/24h increases R to (2-1)/3 = 0.333.
    _, _, _ = gps_report(rep2, lon=85.3904, lat=22.0259, observed_at=now, landmark='Second independent reporter')
    d2 = rv.get(f"/api/v1/cases/{r1['case_id']}").json()['data']
    assert d2['priority']['components']['R']['value'] == pytest.approx(0.333, abs=0.002)

    # Override priority band with reason and verify queue priority sort + source preservation.
    ov = post(rv, f"/cases/{r1['case_id']}/priority-override", {'expected_version': v1['case_version'], 'priority_band': 'inspect_first', 'reason': 'School route timing concern.'})
    d3 = rv.get(f"/api/v1/cases/{r1['case_id']}").json()['data']
    assert d3['priority']['band'] == 'inspect_first'
    assert d3['priority']['override']['reason'] == 'School route timing concern.'
    assert d3['report']['landmark_text'] == 'Near demo school 1'
    assert any(e['event_type'] == 'priority_overridden' for e in d3['events'])

    q = rv.get('/api/v1/cases', params={'site_id': str(SITE), 'sort': 'priority'}).json()
    assert len(q['data']) >= 1
    assert 'priority' in q['data'][0]

    # Clear override cleanly.
    post(rv, f"/cases/{r1['case_id']}/priority-override", {'expected_version': ov['case_version'], 'priority_band': None, 'reason': 'Return to rule band.'})
    d4 = rv.get(f"/api/v1/cases/{r1['case_id']}").json()['data']
    assert d4['priority']['override'] is None


def test_fr11_nearby_repeat_candidates_linking_and_no_auto_delete():
    rep1 = login('reporter')
    rep2 = login('reporter2')
    rv = login('reviewer')
    now = datetime.now(timezone.utc) - timedelta(days=random.randint(3, 300))

    # Report A and B within 250m and 24h on Site A
    _, _, a = gps_report(rep1, lon=85.3910, lat=22.0260, observed_at=now, landmark='FR11 point A')
    _, _, b = gps_report(rep2, lon=85.3915, lat=22.0262, observed_at=now - timedelta(hours=2), landmark='FR11 point B (~55m)')
    # Report C far away (>1km) and Report D >24h old
    _, _, c_far = gps_report(rep2, lon=85.4200, lat=22.0500, observed_at=now, landmark='FR11 far away')
    _, _, d_old = gps_report(rep2, lon=85.3911, lat=22.0260, observed_at=now - timedelta(hours=30), landmark='FR11 too old')

    detail_a = rv.get(f"/api/v1/cases/{a['case_id']}").json()['data']
    cand_ids = {x['case_id'] for x in detail_a['related_candidates']}
    assert b['case_id'] in cand_ids
    assert c_far['case_id'] not in cand_ids
    assert d_old['case_id'] not in cand_ids
    assert a['case_id'] not in cand_ids
    cand_b = next(x for x in detail_a['related_candidates'] if x['case_id'] == b['case_id'])
    assert 'within_250m_24h' in cand_b['match_reasons']
    assert cand_b['distance_m'] is not None and cand_b['distance_m'] < 250

    # Link A -> B with Idempotency-Key replay check
    key = str(uuid.uuid4())
    link_body = {'expected_version': 1, 'target_case_id': b['case_id'], 'link_type': 'nearby_repeat', 'reason': 'Same corridor dust episode within 250m.'}
    link_res = post(rv, f"/cases/{a['case_id']}/links", link_body, key=key, status=201)
    assert post(rv, f"/cases/{a['case_id']}/links", link_body, key=key, status=201)['link_id'] == link_res['link_id']

    # Duplicate reverse link B -> A is rejected with 409; self-link is 422
    assert rv.post(f"/api/v1/cases/{b['case_id']}/links", json={'expected_version': 1, 'target_case_id': a['case_id'], 'link_type': 'nearby_repeat', 'reason': 'Reverse duplicate'}, headers={'Idempotency-Key': str(uuid.uuid4())}).status_code == 409
    assert rv.post(f"/api/v1/cases/{a['case_id']}/links", json={'expected_version': link_res['case_version'], 'target_case_id': a['case_id'], 'link_type': 'related', 'reason': 'Self'}, headers={'Idempotency-Key': str(uuid.uuid4())}).status_code == 422

    # Both independent reports and cases remain intact and reviewable!
    assert rep1.get(f"/api/v1/reports/{a['report_id']}").status_code == 200
    assert rep2.get(f"/api/v1/reports/{b['report_id']}").status_code == 200
    assert rv.get(f"/api/v1/cases/{b['case_id']}").json()['data']['links'][0]['linked_case_id'] == a['case_id']

    # Cross-site link is rejected and DB FK rejects cross-site case_links
    with admin() as db:
        wrong_cid = str(uuid.uuid4())
        wrong_rid = str(uuid.uuid4())
        db.execute("INSERT INTO reports(id,tenant_id,site_id,reporter_id,client_report_id,payload_hash,category,landmark_text,location_source,observed_at,schema_version,privacy_notice_version) VALUES(%s,%s,%s,%s,%s,'h','dust_event','Site B','landmark',now(),1,'demo-1')", (wrong_rid, TENANT, SITE_B, USER['wrongsite']['id'], str(uuid.uuid4())))
        db.execute('INSERT INTO cases(id,tenant_id,site_id,primary_report_id) VALUES(%s,%s,%s,%s)', (wrong_cid, TENANT, SITE_B, wrong_rid))
    assert rv.post(f"/api/v1/cases/{a['case_id']}/links", json={'expected_version': link_res['case_version'], 'target_case_id': wrong_cid, 'link_type': 'related', 'reason': 'Cross site'}, headers={'Idempotency-Key': str(uuid.uuid4())}).status_code == 404
    with transaction(TENANT) as db:
        with pytest.raises(psycopg.errors.ForeignKeyViolation):
            with db.transaction():
                db.execute("INSERT INTO case_links(id,tenant_id,site_id,source_case_id,target_case_id,link_type,reason,actor_id) VALUES(%s,%s,%s,%s,%s,'related','bad',%s)", (str(uuid.uuid4()), TENANT, SITE, a['case_id'], wrong_cid, USER['reviewer']['id']))


def test_fr11_media_byte_reuse_candidate():
    rep1, _, r1 = report(login('reporter'))
    rep2, _, r2 = report(login('reporter2'))
    rv = login('reviewer')
    buf = BytesIO()
    Image.new('RGB', (30, 20), (random.randint(0, 255), random.randint(0, 255), random.randint(0, 255))).save(buf, 'PNG')
    shared_bytes = buf.getvalue()
    mid1 = media(rep1, r1['report_id'], body=shared_bytes)
    mid2 = media(rep2, r2['report_id'], body=shared_bytes)
    assert process_media(mid1) == 'ready'
    assert process_media(mid2) == 'ready'
    rel = rv.get(f"/api/v1/cases/{r1['case_id']}/related").json()['data']
    match = next((x for x in rel['related_candidates'] if x['case_id'] == r2['case_id']), None)
    assert match is not None
    assert match['byte_match'] is True
    assert 'media_sha256_match' in match['match_reasons']


def test_fr12_csv_export_formula_escaping_privacy_and_audit():
    rep = login('reporter')
    rv = login('reviewer')
    _, _, r = gps_report(rep, landmark='=HYPERLINK("http://bad.example","click")', description='+CMD|calc')

    # Unauthorized roles cannot export
    for actor_name in ['reporter', 'inspector', 'contractor', 'admin', 'wrongsite', 'outsider']:
        assert login(actor_name).get('/api/v1/cases/export', params={'site_id': str(SITE)}).status_code in (403, 404)

    res = rv.get('/api/v1/cases/export', params={'site_id': str(SITE), 'case_id': r['case_id']})
    assert res.status_code == 200
    assert 'text/csv' in res.headers['content-type']
    body = res.text
    assert BOUNDARY_NOTICE in body
    # Reporter identity excluded by default
    assert DATA['accounts'][0]['identifier'] not in body
    assert 'Reporter · demo' not in body
    assert 'Reporter Identity: Excluded by default' in body
    assert USER['reporter']['id'] not in body

    lines = [line for line in body.splitlines() if not line.startswith('#')]
    rows_csv = list(csv.DictReader(StringIO('\n'.join(lines))))
    assert len(rows_csv) == 1
    assert rows_csv[0]['case_id'] == r['case_id']
    assert rows_csv[0]['landmark_text'].startswith("'=")
    assert rows_csv[0]['description'].startswith("'+")

    summary = rv.get(f"/api/v1/cases/{r['case_id']}/summary").json()['data']
    assert summary['boundary_notice'] == BOUNDARY_NOTICE
    assert summary['provenance']['reporter_identity_included'] is False
    assert 'reporter_id' not in summary['report']

    with transaction(TENANT) as db:
        assert one(db, "SELECT count(*) AS n FROM audit_events WHERE action='cases_export' AND resource_id=%s", (r['case_id'],))['n'] >= 1
        assert one(db, "SELECT count(*) AS n FROM audit_events WHERE action='case_summary_view' AND resource_id=%s", (r['case_id'],))['n'] >= 1


def test_fr05_original_download_and_fr07_unable_to_access_followup():
    rep = login('reporter')
    rv = login('reviewer')
    ins = login('inspector')
    _, _, r = report(rep)
    mid = media(rep, r['report_id'])
    assert process_media(mid) == 'ready'

    # Reviewer can fetch original upload variant; reporter cannot
    assert rep.get(f'/api/v1/media/{mid}/download', params={'variant': 'original'}).status_code == 403
    orig = rv.get(f'/api/v1/media/{mid}/download', params={'variant': 'original'}).json()['data']
    assert orig['variant'] == 'original'
    assert rv.get(orig['url']).status_code == 200

    # FR07 unable_to_access -> reviewer can re-assign another inspection
    v1 = post(rv, f"/cases/{r['case_id']}/review", {'expected_version': 1, 'decision': 'accept_for_inspection', 'visual_relevance': 'uncertain', 'note': 'Check access.'})
    t1 = post(rv, f"/cases/{r['case_id']}/assign", {'expected_version': v1['case_version'], 'assignee_id': USER['inspector']['id'], 'due_at': (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat(), 'instructions': 'Visit gate.'})
    i1 = post(ins, f"/tasks/{t1['task_id']}/inspections", {'expected_version': 1, 'finding': 'unable_to_access', 'visited_at': datetime.now(timezone.utc).isoformat(), 'note': 'Gate locked during shift.'}, status=201)
    assert i1['status'] == 'inspected'

    t2 = post(rv, f"/cases/{r['case_id']}/assign", {'expected_version': i1['case_version'], 'assignee_id': USER['inspector']['id'], 'due_at': (datetime.now(timezone.utc) + timedelta(hours=4)).isoformat(), 'instructions': 'Re-visit with site pass.'})
    assert t2['status'] == 'assigned'
