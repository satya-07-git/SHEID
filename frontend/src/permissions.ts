import type {Membership, User} from './api';

// Only for grants cached before the capability contract existed. Current sessions
// carry the server's capabilities; even an empty server list overrides this map.
const legacy: Record<string, readonly string[]> = {
  reporter: ['report.create', 'report.own', 'field.sync'],
  inspector: ['report.create', 'report.own', 'field.sync', 'task.assigned', 'inspection.record', 'mitigation.record'],
  contractor: ['report.own', 'field.sync', 'task.assigned', 'mitigation.record'],
  reviewer: ['report.create', 'report.own', 'field.sync', 'case.review', 'case.assign', 'case.close', 'case.reopen'],
  tenant_admin: ['access.manage', 'settings.read'],
};
export const roleLabels: Record<string, string> = {
  reporter: 'Reporter', inspector: 'Inspector', contractor: 'Contractor', reviewer: 'Reviewer', tenant_admin: 'Tenant admin',
};
export function grants(m: Membership, capability: string) {
  return (m.capabilities ?? legacy[m.role] ?? []).includes(capability);
}
export function sitesFor(user: User, capability: string): Membership[] {
  return user.memberships.filter((m, i, all) => grants(m, capability) && all.findIndex(n => n.site_id === m.site_id && grants(n, capability)) === i);
}
export function can(user: User | null, capability: string, site?: string) {
  return Boolean(user?.memberships.some(m => (!site || m.site_id === site) && grants(m, capability)));
}
export function defaultRoute(user: User) {
  if (can(user, 'case.review')) return '/console/review';
  if (can(user, 'task.assigned')) return '/app/tasks';
  if (can(user, 'report.create')) return '/app/report';
  if (can(user, 'access.manage')) return '/console/access';
  if (can(user, 'settings.read') || can(user, 'settings.approve')) return '/console/settings';
  return '/app';
}
export function mayRecordTask(user: User, task: {assignee_id: string; site_id: string; kind: string}) {
  return task.assignee_id === user.id && can(user, task.kind === 'inspection' ? 'inspection.record' : task.kind === 'mitigation' ? 'mitigation.record' : '', task.site_id);
}
