"""Canonical, site-scoped policy (Document 05 sections 4/14, E01/E05/E06/E13/E15).

Capabilities are descriptive grants; resource ownership, assignment, state and independent
review are checked separately. Unknown roles/actions always receive no authority.
"""
ROLE_CAPABILITIES = {
    'reporter': frozenset({'report.create', 'report.own', 'field.sync'}),
    'inspector': frozenset({'report.create', 'report.own', 'field.sync', 'task.assigned', 'inspection.record', 'mitigation.record'}),
    'contractor': frozenset({'report.own', 'field.sync', 'task.assigned', 'mitigation.record'}),
    'reviewer': frozenset({'report.create', 'report.own', 'field.sync', 'case.review', 'case.assign', 'case.close', 'case.reopen'}),
    'tenant_admin': frozenset({'access.manage', 'settings.read', 'settings.write'}),
}
ROLE_LABELS = {'reporter': 'Reporter', 'inspector': 'Inspector', 'contractor': 'Contractor', 'reviewer': 'Reviewer', 'tenant_admin': 'Tenant admin'}
TASK_ROLES = {'inspection': frozenset({'inspector'}), 'mitigation': frozenset({'inspector', 'contractor'})}
OPERATIONAL_ROLES = frozenset({'reporter', 'inspector', 'contractor', 'reviewer'})

def roles(user, site):
    return {m['role'] for m in user['memberships'] if str(m['site_id']) == str(site)}

def capabilities(user, site):
    result=set().union(*(ROLE_CAPABILITIES.get(role, frozenset()) for role in roles(user, site)))
    if str(site) in {str(s) for s in user.get('config_owner_sites',[])}:result.update({'settings.read','settings.approve'})
    if 'case.review' in result and str(site) in {str(s) for s in user.get('export_sites',[])}:result.add('export.create')
    return result

def permits(user, site, capability):
    return capability in capabilities(user, site)

def assigned_task(user, task):
    return str(task['assignee_id']) == str(user['id']) and bool(roles(user, task['site_id']) & TASK_ROLES.get(task['kind'], frozenset()))

def case_actions(user, case):
    if not permits(user, case['site_id'], 'case.review'):
        return []
    state = case['status']
    actions = []
    if state in ('received', 'under_review'): actions.append('review')
    if state == 'under_review': actions.append('assign')
    if state == 'inspected':
        latest = (case.get('results') or [])[-1:]
        if latest and latest[0].get('kind') == 'inspection' and (latest[0].get('payload') or {}).get('finding') == 'unable_to_access':
            actions.append('assign')
        actions.append('mitigation-tasks')
    if state == 'closure_review' and str(case.get('proof_actor_id')) != str(user['id']): actions.append('closure-decision')
    if state in ('closed', 'unsupported'): actions.append('reopen')
    return actions

def task_actions(user, task, case):
    if not assigned_task(user, task) or task['status'] not in ('assigned', 'in_progress', 'rework'):
        return []
    if case['status'] != ('assigned' if task['kind'] == 'inspection' else 'mitigation_pending'):
        return []
    return ['inspections' if task['kind'] == 'inspection' else 'actions']

def default_route(user):
    available = {m['role'] for m in user['memberships']}
    if 'reviewer' in available: return '/console/review'
    if available & {'inspector', 'contractor'}: return '/app/tasks'
    if 'reporter' in available: return '/app/report'
    if 'tenant_admin' in available: return '/console/access'
    return '/app'
