"""Site geofence boundaries, sensitive-place registry and spatial evaluation via PostGIS."""
import atexit
import ipaddress
import json
import math
import os
import time
import urllib.parse
import uuid
from typing import Literal

import httpx
from fastapi import APIRouter, Depends, Request
from pydantic import Field, field_validator

from .db import one, rows, transaction
from .models import Explain
from .security import actor, authorized_transaction, command, command_replay, digest, fail, ident, permits, require_capability, safe

router = APIRouter(prefix='/api/v1')

MAX_GEOJSON_VERTICES = 5000
MAX_OVERPASS_BYTES = 2 * 1024 * 1024
OSM_IMPORT_COOLDOWN_SECONDS = 60
DEFAULT_OVERPASS_URL = 'https://overpass-api.de/api/interpreter'
OVERPASS_HTTP_CLIENT = httpx.Client(
    timeout=12,
    follow_redirects=False,
    limits=httpx.Limits(max_connections=10, max_keepalive_connections=5),
)
atexit.register(OVERPASS_HTTP_CLIENT.close)
_OSM_IMPORT_COOLDOWN: dict[str, float] = {}


def validate_overpass_url(raw_url: str) -> str:
    parsed = urllib.parse.urlsplit((raw_url or '').strip())
    host = (parsed.hostname or '').lower()
    allow_local = os.environ.get('SHIELD_LOCAL_DEMO') == '1' or os.environ.get('SHIELD_ALLOW_LOCAL_OVERPASS') == '1'
    if not host or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError('SHIELD_OVERPASS_URL must be a clean HTTPS URL without credentials, query, or fragment.')
    is_local_host = host in {'localhost', '127.0.0.1', '::1', 'localhost.localdomain'} or host.endswith(('.local', '.internal'))
    if not allow_local:
        if parsed.scheme != 'https':
            raise ValueError('SHIELD_OVERPASS_URL must use https://.')
        if is_local_host:
            raise ValueError('SHIELD_OVERPASS_URL cannot target loopback or internal hosts.')
        try:
            ip = ipaddress.ip_address(host)
        except ValueError:
            ip = None
        if ip is not None and (
            ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified
        ):
            raise ValueError('SHIELD_OVERPASS_URL cannot target private, loopback, or link-local IP addresses.')
    elif parsed.scheme not in {'https', 'http'}:
        raise ValueError('SHIELD_OVERPASS_URL must use http:// or https://.')
    return raw_url.strip()
DEMO_CORRIDOR_POLYGON = {
    'type': 'MultiPolygon',
    'coordinates': [
        [
            [
                [85.365, 22.090],
                [85.395, 22.090],
                [85.395, 22.110],
                [85.365, 22.110],
                [85.365, 22.090],
            ]
        ]
    ],
}
DEMO_SENSITIVE_PLACES = [
    ('Synthetic Joda Corridor School', 'school', 85.3812, 22.1014, True),
    ('Synthetic Barbil Health Sub-Centre', 'clinic', 85.3745, 22.0968, False),
    ('Synthetic Kundrupani Settlement', 'settlement', 85.3885, 22.1055, False),
]


def _validate_ring(ring, counter):
    if not isinstance(ring, list) or len(ring) < 4:
        raise ValueError('Each polygon ring must have at least 4 coordinates.')
    for pt in ring:
        counter[0] += 1
        if counter[0] > MAX_GEOJSON_VERTICES:
            raise ValueError(f'Boundary exceeds maximum of {MAX_GEOJSON_VERTICES} vertices.')
        if not isinstance(pt, (list, tuple)) or len(pt) < 2:
            raise ValueError('Coordinates must be [longitude, latitude] pairs.')
        lon, lat = pt[0], pt[1]
        if (
            isinstance(lon, bool)
            or isinstance(lat, bool)
            or not isinstance(lon, (int, float))
            or not isinstance(lat, (int, float))
            or not (math.isfinite(lon) and math.isfinite(lat))
        ):
            raise ValueError('Coordinates must be numeric.')
        if not (-180 <= lon <= 180 and -90 <= lat <= 90):
            raise ValueError('Coordinates out of WGS84 bounds.')
    if ring[0][:2] != ring[-1][:2]:
        raise ValueError('Polygon rings must be closed (first and last coordinate match).')


def normalize_multipolygon(raw: dict | None) -> dict | None:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError('Boundary must be a GeoJSON object.')
    geom = raw.get('geometry') if raw.get('type') == 'Feature' else raw
    if not isinstance(geom, dict):
        raise ValueError('GeoJSON Feature must contain a geometry object.')
    gtype = geom.get('type')
    coords = geom.get('coordinates')
    counter = [0]
    if gtype == 'Polygon':
        if not isinstance(coords, list) or not coords:
            raise ValueError('Polygon must contain at least one ring.')
        for ring in coords:
            _validate_ring(ring, counter)
        return {'type': 'MultiPolygon', 'coordinates': [coords]}
    if gtype == 'MultiPolygon':
        if not isinstance(coords, list) or not coords:
            raise ValueError('MultiPolygon must contain at least one polygon.')
        for poly in coords:
            if not isinstance(poly, list) or not poly:
                raise ValueError('Each polygon in MultiPolygon must have at least one ring.')
            for ring in poly:
                _validate_ring(ring, counter)
        return {'type': 'MultiPolygon', 'coordinates': coords}
    raise ValueError('Boundary geometry type must be Polygon, MultiPolygon, or Feature.')


class SiteBoundaryUpdate(Explain):
    boundary_geojson: dict | None = None
    buffer_m: int = Field(default=500, ge=0, le=50000)
    boundary_source: str = Field(default='', max_length=500)

    @field_validator('boundary_geojson')
    @classmethod
    def check_geojson(cls, value):
        return normalize_multipolygon(value)


class SensitivePlaceCreate(Explain):
    name: str = Field(min_length=1, max_length=200)
    kind: Literal['school', 'clinic', 'hospital', 'anganwadi', 'settlement', 'water_source', 'other']
    longitude: float = Field(ge=-180, le=180)
    latitude: float = Field(ge=-90, le=90)
    source: str = Field(min_length=1, max_length=500)
    verified: Literal[False] = False

    @field_validator('name', 'source')
    @classmethod
    def strip_nonblank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError('Value cannot be blank.')
        return value.strip()


def site_geofence_summary(c, site_id) -> dict:
    row = one(
        c,
        'SELECT ST_AsGeoJSON(boundary)::jsonb AS boundary_geojson, buffer_m, boundary_source, boundary_updated_at '
        'FROM sites WHERE id=%s',
        (site_id,),
    )
    if not row:
        return {
            'has_boundary': False,
            'boundary_geojson': None,
            'buffer_m': 500,
            'boundary_source': '',
            'boundary_updated_at': None,
        }
    return {
        'has_boundary': row['boundary_geojson'] is not None,
        'boundary_geojson': row['boundary_geojson'],
        'buffer_m': row['buffer_m'],
        'boundary_source': row['boundary_source'] or '',
        'boundary_updated_at': row['boundary_updated_at'],
    }


def evaluate_report_geofence(c, site_id, lon: float | None, lat: float | None) -> dict:
    if lon is None or lat is None:
        return {
            'geofence_status': 'landmark_only',
            'boundary_distance_m': None,
            'nearest_sensitive_id': None,
            'nearest_sensitive_m': None,
        }
    site_eval = one(
        c,
        """
        WITH pt AS (SELECT ST_SetSRID(ST_MakePoint(%s, %s), 4326)::geography AS g)
        SELECT
          CASE
            WHEN s.boundary IS NULL THEN 'unconfigured'
            WHEN ST_Covers(s.boundary, pt.g) THEN 'inside_site'
            WHEN ST_DWithin(s.boundary, pt.g, s.buffer_m) THEN 'buffer_zone'
            ELSE 'outside_site'
          END AS geofence_status,
          CASE
            WHEN s.boundary IS NULL THEN NULL
            WHEN ST_Covers(s.boundary, pt.g) THEN 0.0
            ELSE round(ST_Distance(s.boundary, pt.g)::numeric, 1)::float
          END AS boundary_distance_m
        FROM sites s CROSS JOIN pt
        WHERE s.id = %s
        """,
        (lon, lat, site_id),
    )
    nearest = one(
        c,
        """
        WITH pt AS (SELECT ST_SetSRID(ST_MakePoint(%s, %s), 4326)::geography AS g)
        SELECT sp.id, round(ST_Distance(sp.location, pt.g)::numeric, 1)::float AS dist_m
        FROM sensitive_places sp CROSS JOIN pt
        WHERE sp.site_id = %s AND ST_DWithin(sp.location, pt.g, 50000)
        ORDER BY ST_Distance(sp.location, pt.g) ASC, sp.id ASC
        LIMIT 1
        """,
        (lon, lat, site_id),
    )
    return {
        'geofence_status': site_eval['geofence_status'] if site_eval else 'unconfigured',
        'boundary_distance_m': site_eval['boundary_distance_m'] if site_eval else None,
        'nearest_sensitive_id': nearest['id'] if nearest else None,
        'nearest_sensitive_m': nearest['dist_m'] if nearest else None,
    }


def nearest_sensitive_for_report(
    c,
    site_id,
    lon: float | None,
    lat: float | None,
    verified_only: bool = False,
) -> dict | None:
    if lon is None or lat is None:
        return None
    verified_clause = ' AND sp.verified' if verified_only else ''
    return one(
        c,
        f"""
        WITH pt AS (SELECT ST_SetSRID(ST_MakePoint(%s, %s), 4326)::geography AS g)
        SELECT sp.id, sp.name, sp.kind, sp.source, sp.verified, sp.verified_at,
               round(ST_Distance(sp.location, pt.g)::numeric, 1)::float AS distance_m
        FROM sensitive_places sp CROSS JOIN pt
        WHERE sp.site_id = %s{verified_clause} AND ST_DWithin(sp.location, pt.g, 50000)
        ORDER BY ST_Distance(sp.location, pt.g) ASC, sp.id ASC
        LIMIT 1
        """,
        (lon, lat, site_id),
    )


def list_sensitive_places(c, site_id) -> list[dict]:
    return rows(
        c,
        'SELECT id, name, kind, ST_X(location::geometry)::float AS longitude, '
        'ST_Y(location::geometry)::float AS latitude, source, verified, verified_at, created_at '
        'FROM sensitive_places WHERE site_id=%s ORDER BY kind, name, id LIMIT 500',
        (site_id,),
    )


def _require_geofence_admin(c, u, site_id, lock_mode: str = 'exclusive'):
    require_capability(u, site_id, 'settings.write')
    lock_fn = 'pg_advisory_xact_lock' if lock_mode == 'exclusive' else 'pg_advisory_xact_lock_shared'
    c.execute(f'SELECT {lock_fn}(hashtextextended(%s,0))', ('geofence:' + str(site_id),))
    found = one(
        c,
        "SELECT 1 FROM memberships m JOIN sites s ON s.id=m.site_id "
        "WHERE m.site_id=%s AND m.user_id=%s AND m.role='tenant_admin' AND m.active AND s.active",
        (site_id, u['id']),
    )
    if not found:
        fail(403, 'Site administration access was revoked. Refresh your session.')


def _require_geofence_approver(c, u, site_id, lock_mode: str = 'exclusive'):
    if not (permits(u, site_id, 'settings.approve') or permits(u, site_id, 'case.review')):
        fail(403, 'A site configuration owner or reviewer is required to approve or verify geofence data.')
    lock_fn = 'pg_advisory_xact_lock' if lock_mode == 'exclusive' else 'pg_advisory_xact_lock_shared'
    c.execute(f'SELECT {lock_fn}(hashtextextended(%s,0))', ('geofence:' + str(site_id),))
    found = one(
        c,
        "SELECT 1 FROM sites s WHERE s.id=%s AND s.active AND ("
        "EXISTS(SELECT 1 FROM site_config_owners o JOIN memberships m ON m.site_id=o.site_id AND m.user_id=o.user_id AND m.active WHERE o.site_id=s.id AND o.user_id=%s AND o.active) "
        "OR EXISTS(SELECT 1 FROM memberships m WHERE m.site_id=s.id AND m.user_id=%s AND m.role='reviewer' AND m.active)"
        ")",
        (site_id, u['id'], u['id']),
    )
    if not found:
        fail(403, 'Geofence approval access was revoked. Refresh your session.')


@router.get('/sites/{site_id}/geofence')
def get_geofence(site_id: uuid.UUID, request: Request, u=Depends(actor)):
    if not any(permits(u, site_id, cap) for cap in ('field.sync', 'case.review', 'settings.read')):
        fail(403, 'You do not have access to this site.')
    with authorized_transaction(u) as c:
        summary = site_geofence_summary(c, site_id)
        places = list_sensitive_places(c, site_id) if any(permits(u, site_id, cap) for cap in ('case.review', 'settings.read')) else []
    return {'data': safe({**summary, 'sensitive_places': places}), 'request_id': request.state.request_id}


def _apply_boundary_update(c, u, site_id, boundary_geojson, buffer_m: int, boundary_source: str, request_id: str):
    if boundary_geojson is None:
        c.execute(
            'UPDATE sites SET boundary=NULL, buffer_m=%s, boundary_source=%s, boundary_updated_at=clock_timestamp() WHERE id=%s',
            (buffer_m, boundary_source, site_id),
        )
    else:
        raw = json.dumps(boundary_geojson)
        valid = one(c, 'SELECT ST_IsValid(ST_SetSRID(ST_GeomFromGeoJSON(%s), 4326)) AS ok', (raw,))
        if not valid or not valid['ok']:
            fail(422, 'Boundary geometry is invalid or self-intersecting.')
        c.execute(
            'UPDATE sites SET boundary=ST_Multi(ST_SetSRID(ST_GeomFromGeoJSON(%s), 4326))::geography, '
            'buffer_m=%s, boundary_source=%s, boundary_updated_at=clock_timestamp() WHERE id=%s',
            (raw, buffer_m, boundary_source, site_id),
        )
    c.execute(
        'INSERT INTO audit_events(id,tenant_id,actor_id,action,resource_id,request_id,created_at) '
        'VALUES(%s,%s,%s,%s,%s,%s,clock_timestamp())',
        (ident(), u['tenant_id'], u['id'], 'site_geofence_updated', site_id, request_id),
    )
    return site_geofence_summary(c, site_id)


@router.put('/sites/{site_id}/geofence/boundary')
def update_boundary(site_id: uuid.UUID, body: SiteBoundaryUpdate, request: Request, u=Depends(actor)):
    fail(403, 'Boundary changes require a proposal and second-person approval.')


@router.post('/sites/{site_id}/geofence/boundary/proposals', status_code=201)
def propose_boundary(site_id: uuid.UUID, body: SiteBoundaryUpdate, request: Request, u=Depends(actor)):
    if body.boundary_geojson is not None and not body.boundary_source.strip():
        fail(422, 'Provide source provenance when saving a site boundary.')
    with authorized_transaction(u) as c:
        _require_geofence_admin(c, u, site_id)

        def perform():
            if body.boundary_geojson is not None:
                raw = json.dumps(body.boundary_geojson)
                valid = one(c, 'SELECT ST_IsValid(ST_SetSRID(ST_GeomFromGeoJSON(%s), 4326)) AS ok', (raw,))
                if not valid or not valid['ok']:
                    fail(422, 'Boundary geometry is invalid or self-intersecting.')
            proposal_id = ident()
            proposal_data = {
                'proposal_id': proposal_id,
                'site_id': str(site_id),
                'proposer_id': str(u['id']),
                'boundary_geojson': body.boundary_geojson,
                'buffer_m': body.buffer_m,
                'boundary_source': body.boundary_source.strip(),
                'status': 'awaiting_approval',
            }
            c.execute(
                'INSERT INTO sync_operations(tenant_id,actor_id,route,operation_id,payload_hash,response) '
                'VALUES(%s,%s,%s,%s,%s,%s)',
                (
                    u['tenant_id'],
                    u['id'],
                    f'/api/v1/sites/{site_id}/geofence/boundary/proposals/record',
                    proposal_id,
                    digest(proposal_data),
                    json.dumps(safe(proposal_data)),
                ),
            )
            c.execute(
                'INSERT INTO audit_events(id,tenant_id,actor_id,action,resource_id,request_id,created_at) '
                'VALUES(%s,%s,%s,%s,%s,%s,clock_timestamp())',
                (ident(), u['tenant_id'], u['id'], 'site_geofence_proposed', site_id, request.state.request_id),
            )
            return proposal_data

        result = command(c, u, request, body.model_dump(mode='json'), perform)
    return {'data': safe(result), 'request_id': request.state.request_id}


@router.post('/sites/{site_id}/geofence/boundary/proposals/{proposal_id}/approve')
def approve_boundary(site_id: uuid.UUID, proposal_id: uuid.UUID, body: Explain, request: Request, u=Depends(actor)):
    with authorized_transaction(u) as c:
        _require_geofence_approver(c, u, site_id)

        def perform():
            row = one(
                c,
                'SELECT actor_id, response FROM sync_operations '
                'WHERE tenant_id=%s AND route=%s AND operation_id=%s FOR UPDATE',
                (u['tenant_id'], f'/api/v1/sites/{site_id}/geofence/boundary/proposals/record', str(proposal_id)),
            )
            if not row:
                fail(404, 'Geofence boundary proposal is not available.')
            if str(row['actor_id']) == str(u['id']):
                fail(403, 'A different authorized actor must approve this boundary change.')
            proposal = row['response'] or {}
            if proposal.get('status') != 'awaiting_approval':
                fail(409, 'This boundary proposal has already been applied.')
            summary = _apply_boundary_update(
                c,
                u,
                site_id,
                proposal.get('boundary_geojson'),
                int(proposal.get('buffer_m', 500)),
                str(proposal.get('boundary_source', '')),
                request.state.request_id,
            )
            updated_proposal = {**proposal, 'status': 'approved', 'approver_id': str(u['id'])}
            c.execute(
                'UPDATE sync_operations SET response=%s WHERE tenant_id=%s AND route=%s AND operation_id=%s',
                (
                    json.dumps(safe(updated_proposal)),
                    u['tenant_id'],
                    f'/api/v1/sites/{site_id}/geofence/boundary/proposals/record',
                    str(proposal_id),
                ),
            )
            return {**summary, 'proposal_id': str(proposal_id), 'status': 'approved'}

        result = command(c, u, request, body.model_dump(mode='json'), perform)
    return {'data': safe(result), 'request_id': request.state.request_id}


@router.post('/sites/{site_id}/sensitive-places', status_code=201)
def add_sensitive_place(site_id: uuid.UUID, body: SensitivePlaceCreate, request: Request, u=Depends(actor)):
    with authorized_transaction(u) as c:
        _require_geofence_admin(c, u, site_id)

        def perform():
            pid = ident()
            c.execute(
                'INSERT INTO sensitive_places(id,tenant_id,site_id,name,kind,location,source,verified,verified_at,actor_id,created_at) '
                'VALUES(%s,%s,%s,%s,%s,ST_SetSRID(ST_MakePoint(%s,%s),4326)::geography,%s,false,NULL,%s,clock_timestamp())',
                (
                    pid,
                    u['tenant_id'],
                    site_id,
                    body.name,
                    body.kind,
                    body.longitude,
                    body.latitude,
                    body.source,
                    u['id'],
                ),
            )
            c.execute(
                'INSERT INTO audit_events(id,tenant_id,actor_id,action,resource_id,request_id,created_at) '
                'VALUES(%s,%s,%s,%s,%s,%s,clock_timestamp())',
                (ident(), u['tenant_id'], u['id'], 'sensitive_place_added', pid, request.state.request_id),
            )
            c.execute(
                'INSERT INTO audit_events(id,tenant_id,actor_id,action,resource_id,request_id,created_at) '
                'VALUES(%s,%s,%s,%s,%s,%s,clock_timestamp())',
                (ident(), u['tenant_id'], u['id'], 'site_sensitive_places_changed', site_id, request.state.request_id),
            )
            return one(
                c,
                'SELECT id, name, kind, ST_X(location::geometry)::float AS longitude, '
                'ST_Y(location::geometry)::float AS latitude, source, verified, verified_at, created_at '
                'FROM sensitive_places WHERE id=%s',
                (pid,),
            )

        result = command(c, u, request, body.model_dump(mode='json'), perform)
    return {'data': safe(result), 'request_id': request.state.request_id}


@router.post('/sites/{site_id}/sensitive-places/{place_id}/verify')
def verify_sensitive_place(site_id: uuid.UUID, place_id: uuid.UUID, body: Explain, request: Request, u=Depends(actor)):
    with authorized_transaction(u) as c:
        _require_geofence_approver(c, u, site_id)

        def perform():
            place = one(
                c,
                'SELECT id, actor_id, verified FROM sensitive_places WHERE id=%s AND site_id=%s FOR UPDATE',
                (place_id, site_id),
            )
            if not place:
                fail(404, 'Sensitive place is not available at this site.')
            if str(place['actor_id']) == str(u['id']):
                fail(403, 'A different authorized actor must verify this sensitive place.')
            c.execute(
                'UPDATE sensitive_places SET verified=true, verified_at=clock_timestamp() WHERE id=%s AND site_id=%s',
                (place_id, site_id),
            )
            c.execute(
                'INSERT INTO audit_events(id,tenant_id,actor_id,action,resource_id,request_id,created_at) '
                'VALUES(%s,%s,%s,%s,%s,%s,clock_timestamp())',
                (ident(), u['tenant_id'], u['id'], 'sensitive_place_verified', place_id, request.state.request_id),
            )
            c.execute(
                'INSERT INTO audit_events(id,tenant_id,actor_id,action,resource_id,request_id,created_at) '
                'VALUES(%s,%s,%s,%s,%s,%s,clock_timestamp())',
                (ident(), u['tenant_id'], u['id'], 'site_sensitive_places_changed', site_id, request.state.request_id),
            )
            return one(
                c,
                'SELECT id, name, kind, ST_X(location::geometry)::float AS longitude, '
                'ST_Y(location::geometry)::float AS latitude, source, verified, verified_at, created_at '
                'FROM sensitive_places WHERE id=%s',
                (place_id,),
            )

        result = command(c, u, request, body.model_dump(mode='json'), perform)
    return {'data': safe(result), 'request_id': request.state.request_id}


@router.delete('/sites/{site_id}/sensitive-places/{place_id}')
def delete_sensitive_place(site_id: uuid.UUID, place_id: uuid.UUID, request: Request, u=Depends(actor)):
    with authorized_transaction(u) as c:
        _require_geofence_admin(c, u, site_id)
        place = one(
            c,
            'SELECT id, actor_id, verified FROM sensitive_places WHERE id=%s AND site_id=%s FOR UPDATE',
            (place_id, site_id),
        )
        if not place:
            fail(404, 'Sensitive place is not available at this site.')
        if place['verified'] and not permits(u, site_id, 'settings.approve'):
            fail(403, 'Removing a verified sensitive place requires a site configuration owner.')
        c.execute('DELETE FROM sensitive_places WHERE id=%s AND site_id=%s', (place_id, site_id))
        c.execute(
            'INSERT INTO audit_events(id,tenant_id,actor_id,action,resource_id,request_id,created_at) '
            'VALUES(%s,%s,%s,%s,%s,%s,clock_timestamp())',
            (ident(), u['tenant_id'], u['id'], 'sensitive_place_deleted', place_id, request.state.request_id),
        )
        c.execute(
            'INSERT INTO audit_events(id,tenant_id,actor_id,action,resource_id,request_id,created_at) '
            'VALUES(%s,%s,%s,%s,%s,%s,clock_timestamp())',
            (ident(), u['tenant_id'], u['id'], 'site_sensitive_places_changed', site_id, request.state.request_id),
        )
    return {'data': {'deleted': str(place_id)}, 'request_id': request.state.request_id}


@router.post('/sites/{site_id}/geofence/seed-demo')
def seed_demo_geofence(site_id: uuid.UUID, body: Explain, request: Request, u=Depends(actor)):
    if os.environ.get('SHIELD_DEPLOYMENT_ENV') == 'production':
        fail(403, 'Demo geofence seeding is disabled in production.')
    with authorized_transaction(u) as c:
        _require_geofence_admin(c, u, site_id)

        def perform():
            if one(c, 'SELECT 1 FROM sites WHERE id=%s AND boundary IS NOT NULL', (site_id,)):
                fail(409, 'Clear the existing site boundary before loading demo geofence data.')
            raw = json.dumps(DEMO_CORRIDOR_POLYGON)
            c.execute(
                'UPDATE sites SET boundary=ST_Multi(ST_SetSRID(ST_GeomFromGeoJSON(%s), 4326))::geography, '
                'buffer_m=500, boundary_source=%s, boundary_updated_at=clock_timestamp() WHERE id=%s',
                (raw, 'Synthetic Joda-Barbil demo corridor (22.10N, 85.38E; illustrative only)', site_id),
            )
            for name, kind, lon, lat, verified in DEMO_SENSITIVE_PLACES:
                pid = str(uuid.uuid5(uuid.NAMESPACE_URL, f'shield-demo-sensitive/{site_id}/{name}'))
                c.execute(
                    'INSERT INTO sensitive_places(id,tenant_id,site_id,name,kind,location,source,verified,verified_at,actor_id,created_at) '
                    'VALUES(%s,%s,%s,%s,%s,ST_SetSRID(ST_MakePoint(%s,%s),4326)::geography,%s,%s,'
                    'CASE WHEN %s THEN clock_timestamp() ELSE NULL END,%s,clock_timestamp()) '
                    'ON CONFLICT(id) DO NOTHING',
                    (
                        pid,
                        u['tenant_id'],
                        site_id,
                        name,
                        kind,
                        lon,
                        lat,
                        'Synthetic Joda-Barbil demo fixture (illustrative only)',
                        verified,
                        verified,
                        u['id'],
                    ),
                )
            c.execute(
                'INSERT INTO audit_events(id,tenant_id,actor_id,action,resource_id,request_id,created_at) '
                'VALUES(%s,%s,%s,%s,%s,%s,clock_timestamp())',
                (ident(), u['tenant_id'], u['id'], 'site_geofence_demo_seeded', site_id, request.state.request_id),
            )
            return {**site_geofence_summary(c, site_id), 'sensitive_places': list_sensitive_places(c, site_id)}

        result = command(c, u, request, body.model_dump(mode='json'), perform)
    return {'data': safe(result), 'request_id': request.state.request_id}


@router.post('/sites/{site_id}/sensitive-places/import-osm')
def import_osm_sensitive_places(site_id: uuid.UUID, body: Explain, request: Request, u=Depends(actor)):
    """Fetch nearby schools/hospitals/clinics from OpenStreetMap Overpass for the configured site bbox."""
    body_payload = body.model_dump(mode='json')
    try:
        overpass_url = validate_overpass_url(os.environ.get('SHIELD_OVERPASS_URL', DEFAULT_OVERPASS_URL))
    except ValueError as exc:
        fail(500, str(exc))

    cooldown_key = f"{u['tenant_id']}:{site_id}"
    with authorized_transaction(u) as c:
        _require_geofence_admin(c, u, site_id, lock_mode='shared')
        replayed = command_replay(c, u, request, body_payload)
        if replayed is not None:
            return {'data': safe(replayed), 'request_id': request.state.request_id}
        recent = one(
            c,
            "SELECT 1 FROM audit_events WHERE tenant_id=%s AND resource_id=%s "
            "AND action='sensitive_places_osm_imported' AND created_at > clock_timestamp() - (%s * interval '1 second') LIMIT 1",
            (u['tenant_id'], site_id, OSM_IMPORT_COOLDOWN_SECONDS),
        )
        now_mono = time.monotonic()
        if recent or _OSM_IMPORT_COOLDOWN.get(cooldown_key, 0.0) > now_mono:
            fail(429, 'OpenStreetMap import is cooling down for this site. Wait a minute before retrying.')
        bbox = one(
            c,
            'SELECT ST_YMin(boundary::geometry) AS s, ST_XMin(boundary::geometry) AS w, '
            'ST_YMax(boundary::geometry) AS n, ST_XMax(boundary::geometry) AS e, '
            'boundary_updated_at, md5(ST_AsBinary(boundary::geometry)) AS boundary_hash '
            'FROM sites WHERE id=%s AND boundary IS NOT NULL',
            (site_id,),
        )
    if not bbox:
        fail(422, 'Configure a site boundary polygon before importing OpenStreetMap places.')

    _OSM_IMPORT_COOLDOWN[cooldown_key] = time.monotonic() + OSM_IMPORT_COOLDOWN_SECONDS
    pad = 0.015
    query = (
        f'[out:json][timeout:10];'
        f'(nwr["amenity"~"^(school|hospital|clinic)$"]'
        f'({bbox["s"] - pad},{bbox["w"] - pad},{bbox["n"] + pad},{bbox["e"] + pad}););'
        f'out center 25;'
    )
    try:
        with OVERPASS_HTTP_CLIENT.stream(
            'POST',
            overpass_url,
            data={'data': query},
            headers={'User-Agent': 'SHIELD-Geofence-Importer/0.1'},
        ) as resp:
            if resp.status_code != 200:
                fail(503, 'OpenStreetMap Overpass is unreachable right now. Add places manually or retry later.')
            raw_chunks = bytearray()
            for chunk in resp.iter_bytes():
                raw_chunks.extend(chunk)
                if len(raw_chunks) > MAX_OVERPASS_BYTES:
                    fail(502, 'OpenStreetMap Overpass response exceeded the size limit.')
            payload = json.loads(raw_chunks.decode('utf-8'))
    except (httpx.RequestError, httpx.StreamError, UnicodeDecodeError, json.JSONDecodeError):
        fail(503, 'OpenStreetMap Overpass is unreachable right now. Add places manually or retry later.')

    raw_elements = payload.get('elements') if isinstance(payload, dict) else []
    elements = raw_elements[:25] if isinstance(raw_elements, list) else []
    with authorized_transaction(u) as c:
        _require_geofence_admin(c, u, site_id, lock_mode='exclusive')

        def perform():
            current = one(
                c,
                'SELECT boundary_updated_at, md5(ST_AsBinary(boundary::geometry)) AS boundary_hash '
                'FROM sites WHERE id=%s AND boundary IS NOT NULL',
                (site_id,),
            )
            if (
                not current
                or current['boundary_updated_at'] != bbox['boundary_updated_at']
                or current['boundary_hash'] != bbox['boundary_hash']
            ):
                fail(409, 'Site boundary changed during OpenStreetMap import. Run the import again.')
            imported = 0
            for el in elements:
                if not isinstance(el, dict):
                    continue
                tags = el.get('tags') or {}
                amenity = tags.get('amenity')
                kind = amenity if amenity in ('school', 'clinic', 'hospital') else 'other'
                name = (tags.get('name') or f'OSM {kind} #{el.get("id")}').strip()[:200]
                lat = el.get('lat') if el.get('lat') is not None else (el.get('center') or {}).get('lat')
                lon = el.get('lon') if el.get('lon') is not None else (el.get('center') or {}).get('lon')
                if (
                    isinstance(lat, bool)
                    or isinstance(lon, bool)
                    or not isinstance(lat, (int, float))
                    or not isinstance(lon, (int, float))
                    or not (math.isfinite(lat) and math.isfinite(lon))
                    or not (-90 <= lat <= 90 and -180 <= lon <= 180)
                ):
                    continue
                pid = str(uuid.uuid5(uuid.NAMESPACE_URL, f'shield-osm/{site_id}/{el.get("type")}/{el.get("id")}'))
                res = one(
                    c,
                    'INSERT INTO sensitive_places(id,tenant_id,site_id,name,kind,location,source,verified,verified_at,actor_id,created_at) '
                    'VALUES(%s,%s,%s,%s,%s,ST_SetSRID(ST_MakePoint(%s,%s),4326)::geography,%s,false,NULL,%s,clock_timestamp()) '
                    'ON CONFLICT(id) DO NOTHING RETURNING id',
                    (pid, u['tenant_id'], site_id, name, kind, lon, lat, 'OpenStreetMap Overpass (unverified import)', u['id']),
                )
                if res:
                    imported += 1
            c.execute(
                'INSERT INTO audit_events(id,tenant_id,actor_id,action,resource_id,request_id,created_at) '
                'VALUES(%s,%s,%s,%s,%s,%s,clock_timestamp())',
                (ident(), u['tenant_id'], u['id'], 'sensitive_places_osm_imported', site_id, request.state.request_id),
            )
            return {'imported': imported, 'sensitive_places': list_sensitive_places(c, site_id)}

        result = command(c, u, request, body_payload, perform)
    return {'data': safe(result), 'request_id': request.state.request_id}
