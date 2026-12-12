import {useEffect, useState, useRef, type FormEvent} from 'react';
import {api, post, type User} from './api';
import {roleLabels, sitesFor} from './permissions';
import {InvitationPanel,ConfigurationEditor} from './admin-p1';

const permissionLabels: Record<string, string> = {
  'report.create': 'Create observations', 'report.own': 'Read your own receipts', 'field.sync': 'Sync permitted field work',
  'task.assigned': 'Read your assigned tasks', 'inspection.record': 'Record assigned inspections', 'mitigation.record': 'Record assigned mitigation',
  'case.review': 'Review authorized site cases', 'case.assign': 'Assign inspections and mitigation', 'case.close': 'Review another actor’s closure proof',
  'case.reopen': 'Reopen disposed cases', 'access.manage': 'Manage site memberships', 'settings.read': 'View approved policy', 'settings.write':'Propose site configuration', 'settings.approve':'Approve and publish site configuration',
};

type Grant = {role: string; active: boolean; version: number};
type ExportGrant = {active: boolean; version: number};
// GET /api/v1/access always returns export_grant ({version: 0, active: false} or latest row) per user.
type Account = {id: string; display_name: string; identifier: string; active: boolean; export_grant: ExportGrant; memberships: Grant[]};
type Change = {id: string; user_id: string; actor_id: string; role: string; active: boolean; version: number; reason: string; occurred_at: string};
type Directory = {site: {id: string; name: string}; users: Account[]; history: Change[]; roles: {role: string; label: string; capabilities: string[]}[]};

export function AccessWorkspace({user, settings, onSiteChange}: {user: User; settings: boolean; onSiteChange: (site: string) => void}) {
  const sites = sitesFor(user, settings ? 'settings.read' : 'access.manage');
  const [site, setSite] = useState(sites[0]?.site_id || '');
  const [data, setData] = useState<Directory | null>(null);
  const [query, setQuery] = useState('');
  const [search, setSearch] = useState('');
  const [cursor, setCursor] = useState('');
  const [next, setNext] = useState('');
  const [target, setTarget] = useState('');
  const [role, setRole] = useState('reporter');
  const [enabled, setEnabled] = useState(true);
  const [reason, setReason] = useState('');
  const [exportReason,setExportReason]=useState('');
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [revision, setRevision] = useState(0);
  const requestRef = useRef<{body: string; key: string} | null>(null);
  const exportRequestRef = useRef<{body: string; key: string} | null>(null);
  const onSiteChangeRef = useRef(onSiteChange);
  onSiteChangeRef.current = onSiteChange;
  const account = data?.users.find(u => u.id === target);
  const existing = account?.memberships.find(m => m.role === role);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true); setData(null); setTarget(''); setError('');
    const params = new URLSearchParams({site_id: site, q: search});
    if (cursor) params.set('cursor', cursor);
    api<{data: Directory; next_cursor: string | null}>((settings?'/access/policy?':'/access?') + params, {signal: controller.signal})
      .then(r => {if (!controller.signal.aborted) {setData(r.data); setNext(r.next_cursor || ''); onSiteChangeRef.current(r.data.site.name)}})
      .catch(e => {if (!controller.signal.aborted) setError(e.message)})
      .finally(() => {if (!controller.signal.aborted) setLoading(false)});
    return () => controller.abort();
  }, [site, search, cursor, revision, settings]);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!account || !reason.trim() || busy) return;
    const body = {site_id: site, user_id: target, role, active: enabled, expected_version: existing?.version || 0, reason: reason.trim()};
    const serialized = JSON.stringify(body);
    if (requestRef.current?.body !== serialized) requestRef.current = {body: serialized, key: crypto.randomUUID()};
    setBusy(true); setError(''); setMessage('');
    try {
      const result = await post('/access/memberships', body, requestRef.current.key);
      setMessage(`${roleLabels[role]} access ${enabled ? 'granted' : 'revoked'} for ${account.display_name}. Revision ${result.data.version} recorded with your reason.`);
      requestRef.current = null; setReason(''); setRevision(x => x + 1);
    } catch (e) {setError((e as Error).message)}
    finally {setBusy(false)}
  }

  return <>
    <div className="page-heading"><div><h1>{settings ? 'Access policy & settings' : 'Site access'}</h1><p>{settings ? 'Current server policy and role responsibilities.' : 'Invite users and manage role/site access in your authorized sites.'}</p></div></div>
    <div className="notice"><p>Admin access is separate from operational review. A different site administrator must change your own roles. Revocation blocks new online actions; disconnected device copies follow their offline access window.</p></div>
    <label>Administration site<select value={site} disabled={busy} onChange={e => {setSite(e.target.value); setCursor(''); setMessage('')}}>{sites.map(m => <option key={m.site_id} value={m.site_id}>{m.site_name}</option>)}</select></label>
    {error && <div className="notice error" role="alert">{error} <button className="button secondary" disabled={busy} onClick={() => setRevision(x => x + 1)}>Refresh access</button></div>}
    {message && <div className="notice" role="status">{message}</div>}
    {loading && <p role="status">Loading authorized access…</p>}
    {data && settings && <>
      <section className="panel"><h2>Role permissions</h2><div className="access-accounts">{data.roles.map(r => <article key={r.role} className="panel"><h3>{r.label}</h3><ul>{r.capabilities.map(c => <li key={c}>{permissionLabels[c] || 'Additional authorized action'}</li>)}</ul></article>)}</div></section>
      <ConfigurationEditor key={site} site={site} user={user}/>
    </>}
    {data && !settings && <>
      <InvitationPanel key={site} site={site} user={user}/>
      <section className="panel">
        <h2>Invited accounts</h2><button className="button secondary" disabled={busy} onClick={()=>setRevision(x=>x+1)}>Refresh accounts</button>
        <form className="access-search" onSubmit={e => {e.preventDefault(); setCursor(''); setSearch(query.trim())}}><label>Find an invited account<input value={query} maxLength={200} onChange={e => setQuery(e.target.value)} placeholder="Name or invited email" /></label><button className="button secondary" disabled={busy}>Search</button></form>
        <p className="small">Showing up to 50 organization accounts. Grants and history below are scoped to the selected site.</p>
        {!data.users.length && <p>No invited accounts match this search.</p>}
        <div className="access-accounts">{data.users.map(u => <article key={u.id} className="panel">
          <h3>{u.display_name}{u.id === user.id ? ' (you)' : ''}</h3><p>{u.identifier}</p>
          <p>{u.memberships.filter(m => m.active).map(m => roleLabels[m.role]).join(' · ') || 'No active role at this site'}</p>
          {!u.active && <p>Identity disabled</p>}
          {u.id !== user.id && <button className="button secondary" type="button" disabled={busy} onClick={() => {setTarget(u.id); setRole('reporter'); setEnabled(!u.memberships.some(m => m.role === 'reporter' && m.active)); setExportReason(''); setError('')}}>Manage access for {u.display_name}</button>}
        </article>)}</div>
        <div className="access-pagination"><button className="button secondary" disabled={!cursor || busy} onClick={() => setCursor('')}>First page</button><button className="button secondary" disabled={!next || busy} onClick={() => setCursor(next)}>Next accounts</button></div>
      </section>
      {account && <section className="panel"><h2>Separate export access for {account.display_name}</h2><p>{account.export_grant.active ? 'Granted' : 'Not granted'} · revision {account.export_grant.version}. Requires an active reviewer role at this site; identity export is excluded.</p><label>Export grant reason<input value={exportReason} maxLength={2000} onChange={e=>setExportReason(e.target.value)}/></label><button className="button secondary" disabled={busy||!exportReason.trim()||!navigator.onLine} onClick={async()=>{const body={site_id:site,user_id:account.id,active:!account.export_grant.active,expected_version:account.export_grant.version,reason:exportReason.trim()};const serialized=JSON.stringify(body);if(exportRequestRef.current?.body!==serialized)exportRequestRef.current={body:serialized,key:crypto.randomUUID()};setBusy(true);setError('');setMessage('');try{await post('/access/export-grants',body,exportRequestRef.current.key);exportRequestRef.current=null;setExportReason('');setRevision(x=>x+1);setMessage('Separate export permission recorded.')}catch(e){setError((e as Error).message)}finally{setBusy(false)}}}>{account.export_grant.active ? 'Revoke export access' : 'Grant export access'}</button></section>}
      {account && <form className="panel access-form" onSubmit={submit}>
        <h2>Change access for {account.display_name}</h2>
        <label>Role<select value={role} disabled={busy} onChange={e => {setRole(e.target.value); setEnabled(!account.memberships.some(m => m.role === e.target.value && m.active))}}>{data.roles.map(r => <option key={r.role} value={r.role}>{r.label}</option>)}</select></label>
        <p>Current: {existing?.active ? 'active' : 'not active'} · revision {existing?.version || 0}</p>
        <label>Access decision<select value={enabled ? 'grant' : 'revoke'} disabled={busy} onChange={e => setEnabled(e.target.value === 'grant')}><option value="grant">Grant role</option><option value="revoke">Revoke role</option></select></label>
        <label>Reason for access change<textarea required maxLength={2000} value={reason} disabled={busy} onChange={e => setReason(e.target.value)} /></label>
        {role === 'reviewer' && enabled && <p className="notice">This explicitly grants access to review cases at {data.site.name}. The grant and reason will be recorded.</p>}
        <button className="button" disabled={busy || !reason.trim() || !navigator.onLine || (!existing && !enabled) || Boolean(existing && existing.active === enabled) || (enabled && !account.active)}>{busy ? 'Recording change…' : 'Record access change'}</button>
      </form>}
      <section className="panel"><h2>Recent site access changes</h2>{!data.history.length && <p>No access changes recorded for this site.</p>}{data.history.map(change => <article key={change.id} className="timeline-row"><div><strong>{roleLabels[change.role]} {change.active ? 'granted' : 'revoked'} · revision {change.version}</strong><p>{change.reason}</p><small>Account {change.user_id.slice(0, 8)} · administrator {change.actor_id.slice(0, 8)} · {new Date(change.occurred_at).toLocaleString('en-IN')}</small></div></article>)}</section>
    </>}
  </>;
}
