"""Rule-based triage priority, FR11 nearby candidate detection, and FR12 privacy-safe CSV export."""
import csv
from datetime import datetime, timezone
from io import StringIO
from .db import one, rows

BOUNDARY_NOTICE = 'Reports guide inspection. Photos do not establish AQI, legal violations or health outcomes.'
RELATED_NOTICE = 'Candidate links only. Independent reports and receipts are retained and remain separately reviewable.'
PRIORITY_DISCLAIMER = 'Rule-based inspection triage heuristic (version 1). Not an AQI measurement, health-risk probability, or legal finding.'
AI_NOTICE = 'Visual-cue AI is disabled. Human inspection verifies events; photos do not establish AQI or violations.'
BAND_ORDER = {'inspect_first': 0, 'needs_review': 1, 'routine': 2, 'lower': 3}
FORMULA_PREFIXES = ('=', '+', '-', '@', '\t', '\r')


def csv_safe(val) -> str:
    if val is None:
        return ''
    s = str(val)
    if s and (s[0] in FORMULA_PREFIXES or s.lstrip()[:1] in FORMULA_PREFIXES):
        return "'" + s
    return s


def band_for_score(score: int) -> str:
    if score >= 70:
        return 'inspect_first'
    if score >= 40:
        return 'routine'
    return 'lower'


def score_priority_components(
    *,
    visual_relevance: str | None,
    has_location: bool,
    nearest_sensitive_m: float | None,
    nearest_place_name: str | None,
    independent_recent_count: int | None,
    hours_since_received: float,
    has_field_observation: bool,
    has_independent_link: bool,
    override: dict | None = None,
    as_of: datetime | None = None,
) -> dict:
    now = as_of or datetime.now(timezone.utc)
    if visual_relevance == 'relevant':
        v_val, v_detail = 1.0, 'relevant'
    elif visual_relevance == 'uncertain':
        v_val, v_detail = 0.5, 'uncertain'
    elif visual_relevance == 'not_relevant':
        v_val, v_detail = 0.0, 'not_relevant'
    else:
        v_val, v_detail = None, 'Needs visual review'

    if not has_location:
        n_val, n_detail = None, 'No coordinates'
        r_val, r_detail = None, 'No coordinates for 250m proximity'
    else:
        if nearest_sensitive_m is None:
            n_val, n_detail = None, 'No verified sensitive places for this site'
        else:
            n_val = max(0.0, 1.0 - float(nearest_sensitive_m) / 500.0)
            n_detail = f'{round(nearest_sensitive_m)} m to {nearest_place_name or "verified sensitive place"}'
        cnt = max(1, int(independent_recent_count or 1))
        r_val = min(1.0, max(0, cnt - 1) / 3.0)
        r_detail = f'{cnt} independent report(s) in 250m / 24h'

    a_val = min(1.0, max(0.0, float(hours_since_received) / 24.0))
    a_detail = f'{max(0.0, float(hours_since_received)):.1f} h since received'

    if has_field_observation:
        c_val, c_detail = 1.0, 'visible_dust_observed in field inspection'
    elif has_independent_link:
        c_val, c_detail = 0.5, 'corroborated by linked independent report'
    else:
        c_val, c_detail = 0.0, 'none'

    components = {
        'V': {'label': 'Visual relevance', 'weight': 30, 'value': round(v_val, 3) if v_val is not None else None, 'status': 'known' if v_val is not None else 'unknown', 'detail': v_detail},
        'N': {'label': 'Sensitive place proximity', 'weight': 25, 'value': round(n_val, 3) if n_val is not None else None, 'status': 'known' if n_val is not None else 'unknown', 'detail': n_detail},
        'R': {'label': 'Nearby independent reports (250m / 24h)', 'weight': 20, 'value': round(r_val, 3) if r_val is not None else None, 'status': 'known' if r_val is not None else 'unknown', 'detail': r_detail},
        'A': {'label': 'Report age (hours / 24h)', 'weight': 15, 'value': round(a_val, 3), 'status': 'known', 'detail': a_detail},
        'C': {'label': 'Corroboration', 'weight': 10, 'value': round(c_val, 3), 'status': 'known', 'detail': c_detail},
    }

    raw_items = [(30, v_val), (25, n_val), (20, r_val), (15, a_val), (10, c_val)]
    score_min = round(sum(w * (val if val is not None else 0.0) for w, val in raw_items))
    score_max = round(sum(w * (val if val is not None else 1.0) for w, val in raw_items))
    has_unknowns = any(val is None for _, val in raw_items)
    needs_review = (v_val is None) or (not has_location)
    score = None if has_unknowns else score_min
    computed_band = 'needs_review' if needs_review else band_for_score(score if score is not None else score_min)
    band = override['band'] if override and override.get('band') else computed_band

    return {
        'rule_version': 1,
        'as_of': now,
        'needs_review': needs_review,
        'score': score,
        'score_min': score_min,
        'score_max': score_max,
        'band': band,
        'computed_band': computed_band,
        'override': override,
        'disclaimer': PRIORITY_DISCLAIMER,
        'components': components,
    }


def compute_case_priority(c, case_row: dict, report_row: dict, as_of: datetime | None = None) -> dict:
    now = as_of or datetime.now(timezone.utc)
    has_location = report_row.get('location') is not None
    nearest_sensitive_m = None
    nearest_place_name = None
    independent_recent_count = None
    if has_location:
        sp = one(
            c,
            'SELECT name, ST_Distance(location, %s::geography) AS dist_m FROM sensitive_places WHERE site_id=%s AND verified=true ORDER BY dist_m ASC LIMIT 1',
            (report_row['location'], case_row['site_id']),
        )
        if sp:
            nearest_sensitive_m = float(sp['dist_m'])
            nearest_place_name = sp['name']
        rec = one(
            c,
            'SELECT count(DISTINCT reporter_id) AS n FROM reports WHERE tenant_id=%s AND site_id=%s AND location IS NOT NULL AND ST_DWithin(location, %s::geography, 250.0) AND abs(extract(epoch FROM (observed_at - %s))) <= 86400',
            (case_row['tenant_id'], case_row['site_id'], report_row['location'], report_row['observed_at']),
        )
        independent_recent_count = int(rec['n']) if rec else 1

    has_field_obs = bool(
        one(
            c,
            "SELECT 1 FROM results WHERE case_id=%s AND kind='inspection' AND payload->>'finding'='visible_dust_observed' LIMIT 1",
            (case_row['id'],),
        )
    )
    has_ind_link = bool(
        one(
            c,
            """SELECT 1 FROM case_links cl
               JOIN cases oc ON oc.id = CASE WHEN cl.source_case_id=%s THEN cl.target_case_id ELSE cl.source_case_id END
               JOIN reports orp ON orp.id = oc.primary_report_id
               WHERE (cl.source_case_id=%s OR cl.target_case_id=%s) AND orp.reporter_id <> %s LIMIT 1""",
            (case_row['id'], case_row['id'], case_row['id'], report_row['reporter_id']),
        )
    )

    override = None
    if case_row.get('priority_override_band'):
        actor_name = None
        if case_row.get('priority_override_actor_id'):
            au = one(c, 'SELECT display_name FROM users WHERE id=%s', (case_row['priority_override_actor_id'],))
            actor_name = au['display_name'] if au else None
        override = {
            'band': case_row['priority_override_band'],
            'reason': case_row.get('priority_override_reason'),
            'actor_id': case_row.get('priority_override_actor_id'),
            'actor_name': actor_name,
            'overridden_at': case_row.get('priority_override_at'),
        }

    hours_since_received = (now - report_row['received_at']).total_seconds() / 3600.0
    return score_priority_components(
        visual_relevance=case_row.get('visual_relevance'),
        has_location=has_location,
        nearest_sensitive_m=nearest_sensitive_m,
        nearest_place_name=nearest_place_name,
        independent_recent_count=independent_recent_count,
        hours_since_received=hours_since_received,
        has_field_observation=has_field_obs,
        has_independent_link=has_ind_link,
        override=override,
        as_of=now,
    )


def get_related_candidates(c, case_row: dict, report_row: dict) -> list[dict]:
    cid = case_row['id']
    rid = report_row['id']
    cand_rows = rows(
        c,
        """
        WITH target_hashes AS (
            SELECT DISTINCT sha256 FROM media_assets
            WHERE report_id = %s AND sha256 IS NOT NULL AND state <> 'rejected'
        ),
        existing_links AS (
            SELECT CASE WHEN source_case_id = %s THEN target_case_id ELSE source_case_id END AS other_case_id
            FROM case_links
            WHERE source_case_id = %s OR target_case_id = %s
        )
        SELECT
            c2.id AS case_id,
            r2.id AS report_id,
            c2.status AS case_status,
            r2.category,
            r2.landmark_text,
            r2.observed_at,
            r2.received_at,
            r2.location_source,
            r2.accuracy_m,
            (r2.location IS NOT NULL) AS has_location,
            CASE WHEN %s::geography IS NOT NULL AND r2.location IS NOT NULL
                 THEN round(ST_Distance(%s::geography, r2.location)::numeric, 1)::float
                 ELSE NULL END AS distance_m,
            round((abs(extract(epoch FROM (r2.observed_at - %s))) / 60.0)::numeric, 1)::float AS time_diff_minutes,
            (%s::geography IS NOT NULL AND r2.location IS NOT NULL
             AND ST_DWithin(%s::geography, r2.location, 250.0)
             AND abs(extract(epoch FROM (r2.observed_at - %s))) <= 86400) AS geo_time_match,
            EXISTS (
                SELECT 1 FROM media_assets m2
                JOIN target_hashes th ON th.sha256 = m2.sha256
                WHERE m2.report_id = r2.id AND m2.state <> 'rejected'
            ) AS byte_match,
            EXISTS (SELECT 1 FROM existing_links el WHERE el.other_case_id = c2.id) AS already_linked
        FROM cases c2
        JOIN reports r2 ON r2.id = c2.primary_report_id
        WHERE c2.tenant_id = %s
          AND c2.site_id = %s
          AND c2.id <> %s
          AND (
              (%s::geography IS NOT NULL AND r2.location IS NOT NULL
               AND ST_DWithin(%s::geography, r2.location, 250.0)
               AND abs(extract(epoch FROM (r2.observed_at - %s))) <= 86400)
              OR EXISTS (
                  SELECT 1 FROM media_assets m2
                  JOIN target_hashes th ON th.sha256 = m2.sha256
                  WHERE m2.report_id = r2.id AND m2.state <> 'rejected'
              )
          )
        ORDER BY distance_m ASC NULLS LAST, time_diff_minutes ASC, r2.received_at DESC
        LIMIT 25
        """,
        (
            rid,
            cid, cid, cid,
            report_row['location'], report_row['location'], report_row['observed_at'],
            report_row['location'], report_row['location'], report_row['observed_at'],
            case_row['tenant_id'], case_row['site_id'], cid,
            report_row['location'], report_row['location'], report_row['observed_at'],
        ),
    )

    out = []
    for row in cand_rows:
        reasons = []
        if row['geo_time_match']:
            reasons.append('within_250m_24h')
        if row['byte_match']:
            reasons.append('media_sha256_match')
        qflags = []
        if not row['has_location']:
            qflags.append('landmark_only')
        else:
            if row['location_source'] == 'manual_pin':
                qflags.append('manual_pin')
            if row['accuracy_m'] is None:
                qflags.append('missing_accuracy')
            elif row['accuracy_m'] > 100:
                qflags.append('low_accuracy_gt_100m')
        out.append({
            'case_id': row['case_id'],
            'report_id': row['report_id'],
            'case_status': row['case_status'],
            'category': row['category'],
            'landmark_text': row['landmark_text'],
            'observed_at': row['observed_at'],
            'received_at': row['received_at'],
            'location_source': row['location_source'],
            'accuracy_m': row['accuracy_m'],
            'distance_m': row['distance_m'],
            'time_diff_minutes': row['time_diff_minutes'],
            'match_reasons': reasons,
            'byte_match': bool(row['byte_match']),
            'already_linked': bool(row['already_linked']),
            'quality_flags': qflags,
        })
    return out


def get_case_links(c, case_row: dict) -> list[dict]:
    cid = case_row['id']
    link_rows = rows(
        c,
        """
        SELECT
            cl.id,
            cl.source_case_id,
            cl.target_case_id,
            CASE WHEN cl.source_case_id = %s THEN cl.target_case_id ELSE cl.source_case_id END AS linked_case_id,
            oc.status AS linked_case_status,
            orp.category AS linked_category,
            orp.landmark_text AS linked_landmark_text,
            orp.observed_at AS linked_observed_at,
            cl.link_type,
            cl.reason,
            cl.distance_m,
            cl.byte_match,
            u.display_name AS linked_by_name,
            cl.created_at
        FROM case_links cl
        JOIN cases oc ON oc.id = CASE WHEN cl.source_case_id = %s THEN cl.target_case_id ELSE cl.source_case_id END
        JOIN reports orp ON orp.id = oc.primary_report_id
        JOIN users u ON u.id = cl.actor_id
        WHERE (cl.source_case_id = %s OR cl.target_case_id = %s) AND cl.site_id = %s
        ORDER BY cl.created_at ASC, cl.id ASC
        """,
        (cid, cid, cid, cid, case_row['site_id']),
    )
    return link_rows


def build_cases_csv(c, site_id, site_name: str, case_id=None, status=None, received_from=None, received_to=None) -> str:
    where = (
        'c.site_id=%s AND (%s::uuid IS NULL OR c.id=%s) '
        'AND (%s::text IS NULL OR c.status=%s) '
        'AND (%s::date IS NULL OR r.received_at::date>=%s) '
        'AND (%s::date IS NULL OR r.received_at::date<=%s)'
    )
    case_rows = rows(
        c,
        """
        SELECT c.*, r.id AS rep_id, r.category, r.description, r.landmark_text,
               r.location, r.location_source, r.accuracy_m, r.observed_at, r.received_at,
               r.reporter_id, r.schema_version, r.privacy_notice_version,
               ST_Y(r.location::geometry) AS latitude, ST_X(r.location::geometry) AS longitude
        FROM cases c
        JOIN reports r ON r.id = c.primary_report_id
        WHERE """ + where + ' ORDER BY r.received_at DESC, c.id ASC LIMIT 500',
        (site_id, case_id, case_id, status, status, received_from, received_from, received_to, received_to),
    )

    exported_at = datetime.now(timezone.utc)
    buf = StringIO()
    buf.write(f'# SHIELD Case Export (synthetic demonstration) | {BOUNDARY_NOTICE}\r\n')
    buf.write(f'# Exported At (UTC): {exported_at.isoformat()} | Site: {csv_safe(site_name)} | Reporter Identity: Excluded by default\r\n')
    writer = csv.writer(buf)
    writer.writerow([
        'case_id',
        'report_id',
        'site_name',
        'status',
        'category',
        'observed_at',
        'received_at',
        'location_source',
        'latitude',
        'longitude',
        'accuracy_m',
        'landmark_text',
        'description',
        'visual_relevance',
        'priority_band',
        'priority_score',
        'priority_interval',
        'closure_outcome',
        'disposition',
        'media_summary',
        'links_summary',
        'timeline_summary',
        'provenance',
    ])

    for row in case_rows:
        report_stub = {
            'id': row['rep_id'],
            'location': row['location'],
            'observed_at': row['observed_at'],
            'received_at': row['received_at'],
            'reporter_id': row['reporter_id'],
        }
        prio = compute_case_priority(c, row, report_stub, as_of=exported_at)
        media_items = rows(c, 'SELECT purpose, state FROM media_assets WHERE report_id=%s ORDER BY created_at', (row['rep_id'],))
        media_summary = '; '.join(f"{m['purpose']}:{m['state']}" for m in media_items) if media_items else 'none'
        links = get_case_links(c, row)
        links_summary = '; '.join(f"{l['link_type']}:{l['linked_case_id']}({l['reason']})" for l in links) if links else 'none'
        events = rows(c, 'SELECT version, event_type, occurred_at FROM case_events WHERE case_id=%s ORDER BY version', (row['id'],))
        timeline_summary = ' -> '.join(f"v{e['version']}:{e['event_type']}@{e['occurred_at'].isoformat()}" for e in events)
        interval_str = f"{prio['score_min']}..{prio['score_max']}"
        provenance = f"synthetic-demo; schema=v{row['schema_version']}; notice={row['privacy_notice_version']}; ai=disabled; reporter_identity=excluded"
        writer.writerow([
            csv_safe(row['id']),
            csv_safe(row['rep_id']),
            csv_safe(site_name),
            csv_safe(row['status']),
            csv_safe(row['category']),
            csv_safe(row['observed_at'].isoformat()),
            csv_safe(row['received_at'].isoformat()),
            csv_safe(row['location_source']),
            csv_safe(row['latitude']),
            csv_safe(row['longitude']),
            csv_safe(row['accuracy_m']),
            csv_safe(row['landmark_text']),
            csv_safe(row['description']),
            csv_safe(row['visual_relevance'] or 'unreviewed'),
            csv_safe(prio['band']),
            csv_safe(prio['score'] if prio['score'] is not None else 'needs_review' if prio['needs_review'] else 'interval'),
            csv_safe(interval_str),
            csv_safe(row['closure_outcome']),
            csv_safe(row['disposition']),
            csv_safe(media_summary),
            csv_safe(links_summary),
            csv_safe(timeline_summary),
            csv_safe(provenance),
        ])

    return buf.getvalue()
