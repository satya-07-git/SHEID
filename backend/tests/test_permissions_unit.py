from backend.app.permissions import (
    assigned_task,
    capabilities,
    case_actions,
    default_route,
    permits,
    roles,
    task_actions,
)


def test_roles_and_capabilities_are_site_scoped():
    user = {
        'id': 'u1',
        'memberships': [
            {'site_id': 's1', 'role': 'reporter'},
            {'site_id': 's2', 'role': 'reviewer'},
        ],
        'config_owner_sites': ['s1'],
        'export_sites': ['s2'],
    }
    assert roles(user, 's1') == {'reporter'}
    assert roles(user, 's3') == set()
    assert permits(user, 's1', 'report.create')
    assert permits(user, 's1', 'settings.approve')
    assert not permits(user, 's1', 'export.create')
    assert permits(user, 's2', 'export.create')
    assert not permits(user, 's3', 'report.create')
    assert capabilities(user, 's3') == set()


def test_assigned_task_and_task_actions():
    inspector = {'id': 'u-insp', 'memberships': [{'site_id': 's1', 'role': 'inspector'}]}
    contractor = {'id': 'u-cont', 'memberships': [{'site_id': 's1', 'role': 'contractor'}]}
    insp_task = {'site_id': 's1', 'assignee_id': 'u-insp', 'kind': 'inspection', 'status': 'assigned'}
    bad_task = {'site_id': 's1', 'assignee_id': 'u-cont', 'kind': 'inspection', 'status': 'assigned'}

    assert assigned_task(inspector, insp_task)
    assert not assigned_task(contractor, bad_task)
    assert task_actions(inspector, insp_task, {'status': 'assigned'}) == ['inspections']
    assert task_actions(inspector, insp_task, {'status': 'received'}) == []


def test_case_actions_enforces_separation_of_duties_on_closure():
    reviewer = {'id': 'u-rev', 'memberships': [{'site_id': 's1', 'role': 'reviewer'}]}
    self_case = {'site_id': 's1', 'status': 'closure_review', 'proof_actor_id': 'u-rev'}
    other_case = {'site_id': 's1', 'status': 'closure_review', 'proof_actor_id': 'u-other'}

    assert case_actions(reviewer, self_case) == []
    assert case_actions(reviewer, other_case) == ['closure-decision']


def test_default_route_priority():
    assert default_route({'memberships': [{'site_id': 's1', 'role': 'reviewer'}]}) == '/console/review'
    assert default_route({'memberships': [{'site_id': 's1', 'role': 'inspector'}]}) == '/app/tasks'
    assert default_route({'memberships': [{'site_id': 's1', 'role': 'reporter'}]}) == '/app/report'
    assert default_route({'memberships': [{'site_id': 's1', 'role': 'tenant_admin'}]}) == '/console/access'
    assert default_route({'memberships': []}) == '/app'
