"""Normalize the one route capture added by Vercel's API rewrite.

Application filters remain strict. A caller's arbitrary path/owner/site/tenant
parameters are retained and cannot become authorization input.
"""
from urllib.parse import parse_qsl, urlencode


def vercel_query_string(path: str, query: bytes) -> bytes:
    prefix = '/api/v1/'
    if not path.startswith(prefix):
        return query
    pairs = parse_qsl(query.decode('latin-1'), keep_blank_values=True)
    captures = [value for key, value in pairs if key == 'path']
    # The platform adds exactly the unmatched source capture. Do not swallow a
    # conflicting or duplicate caller field, or accept a client-selected route.
    if captures != [path[len(prefix):]]:
        return query
    return urlencode([(key, value) for key, value in pairs if key != 'path']).encode('ascii')
