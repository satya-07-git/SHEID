from urllib.parse import parse_qsl
import pytest
from backend.app.routing import vercel_query_string


def test_vercel_capture_is_removed_without_changing_business_filters():
    query=b'path=reports&mine=true&client_report_id=receipt&cursor=20'
    assert parse_qsl(vercel_query_string('/api/v1/reports',query).decode())==[
        ('mine','true'),('client_report_id','receipt'),('cursor','20')]


@pytest.mark.parametrize('path,query',[
    ('/api/v1/reports',b'mine=true&owner_id=other'),
    ('/api/v1/reports',b'path=other&mine=true'),
    ('/api/v1/reports',b'path=reports&path=other'),
    ('/api/v1/reports',b'path=reports&path=reports'),
    ('/console/review',b'path=review&site_id=other'),
])
def test_conflicting_duplicate_or_non_api_routing_fields_are_not_swallowed(path,query):
    assert vercel_query_string(path,query)==query


def test_authority_fields_survive_normalization_for_endpoint_rejection():
    query=b'path=reports&owner_id=other&tenant_id=other&site_id=other&mine=true'
    result=parse_qsl(vercel_query_string('/api/v1/reports',query).decode())
    assert result==[('owner_id','other'),('tenant_id','other'),('site_id','other'),('mine','true')]
