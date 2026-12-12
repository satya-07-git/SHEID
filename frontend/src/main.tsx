import React, {useEffect, useRef, useState} from 'react';
import {createRoot} from 'react-dom/client';
import {
  AlertCircle,
  ArrowLeft,
  Camera,
  CheckCircle2,
  ChevronRight,
  ClipboardCheck,
  Clock,
  FilePlus2,
  FileText,
  ListChecks,
  LockKeyhole,
  LogOut,
  MapPin,
  RefreshCw,
  Shield,
} from 'lucide-react';
import {ApiError, api, getSession, getSessionStatus, originalPhotoURL, post, type User, setCsrf, validMediaBytesURL} from './api';
import {authClient, authConfig, authorization, clearProviderSession} from './auth';
import {persistDefaultLanguage, t} from './i18n';
import {Login} from './login';
import {AccountSecurity} from './account-security';
import {can, defaultRoute, sitesFor, roleLabels, mayRecordTask} from './permissions';
import {AccessWorkspace} from './access';
import {Exports,ObservationMap,ReviewExtensions,PublicExplanation} from './extensions';
import {Link, PathContext, go, usePath} from './navigation';
import {
  cacheUser,
  cachedUser,
  db,
  discardBlockedClosure,
  makeDraft,
  offlineShellReady,
  pauseForSignIn,
  prepare,
  putMeta,
  queueReport,
  queueResult,
  readMeta,
  reconcileClosureRequest,
  reconcileTaskIntent,
  refreshOwn,
  replacePhotos,
  replaceResultPhotos,
  resumeSync,
  saveDraft,
  syncAll,
  syncEvents,
  toFiles,
  usableLocation,
  validatePhotos,
  type Draft,
  type LocalFile,
} from './offline';
import './style.css';
import {CaseJourney, FieldReadiness, commitLeavingPage, mayLeavePage, useUnsavedWork} from './workspace';

const labels: Record<string, string> = {
  report_received: 'Report received',
  review_recorded: 'Human review recorded',
  inspection_assigned: 'Inspection assigned',
  inspection_recorded: 'Visit recorded',
  mitigation_assigned: 'Action assigned',
  mitigation_recorded: 'Action recorded',
  closure_requested: 'Independent review requested',
  closure_approve: 'Reviewed closure recorded',
  closure_request_rework: 'Further work requested',
  case_reopened: 'Reopened for review',
  received: 'Received',
  under_review: 'Under review',
  assigned: 'Inspection assigned',
  inspected: 'Visit recorded',
  mitigation_pending: 'Action pending',
  closure_review: 'Awaiting independent review',
  closed: 'Closed',
  unsupported: 'Unsupported',
  draft: 'Draft on this device',
  queued: 'Saved on this device. Not received yet.',
  sending: 'Sending',
  blocked: 'Needs attention',
  auth_required: 'Sign-in required',
  quarantined: 'Photo validation pending',
  ready: 'Photo received',
  rejected: 'Photo rejected',
  uploading: 'Photo waiting',
  reserved: 'Photo waiting',
  expired: 'Photo upload expired',
  submitted: 'Submitted',
  accepted: 'Accepted',
  rework: 'Rework requested',
  inspection: 'Inspection',
  mitigation: 'Mitigation',
  dust_event: 'Suspected dust event',
  road_condition: 'Road condition',
  other: 'Other observation',
  landmark: 'Landmark',
  device_gps: 'Device GPS',
  visible_dust_observed: 'Visible dust observed',
  not_observed_during_visit: 'Not observed during visit',
  unable_to_access: 'Unable to access',
  wrong_location: 'Wrong location',
  referred: 'Referred',
  source: 'Source photo',
  inspection_evidence: 'Inspection evidence',
  action_evidence: 'Action evidence',
  road_cleaning_recorded: 'Road cleaning recorded',
  suppression_activity_recorded: 'Suppression activity recorded',
  monitoring_requested: 'Monitoring requested',
  referral_recorded: 'Referral recorded',
};

const text = (v: string) => {
  if (!v) return 'Unknown';
  if (labels[v]) return labels[v];
  const spaced = v.replaceAll('_', ' ');
  return spaced.charAt(0).toUpperCase() + spaced.slice(1);
};

const taskStatusLabel = (kind: string, status: string) =>
  kind === 'mitigation' && status === 'assigned' ? 'Action assigned' : text(status);

const time = (v: string) =>
  v ? new Date(v).toLocaleString('en-IN', {dateStyle: 'medium', timeStyle: 'short'}) : 'Not available';

function Tag({value, label}: {value: string; label?: string}) {
  return (
    <span
      className={
        'tag ' +
        (value === 'closed' || value === 'ready'
          ? 'complete'
          : ['blocked', 'rejected'].includes(value)
            ? 'attention'
            : '')
      }
    >
      {label || text(value)}
    </span>
  );
}

function Notice({children, error = false}: {children: React.ReactNode; error?: boolean}) {
  return (
    <div className={'notice ' + (error ? 'error' : '')} role={error ? 'alert' : 'status'}>
      <AlertCircle size={18} aria-hidden="true" />
      <div>{children}</div>
    </div>
  );
}

function FieldError({id, message}: {id: string; message?: string}) {
  if (!message) return null;
  return (
    <span className="field-error" id={id}>
      <AlertCircle size={15} aria-hidden="true" />
      <span>{message}</span>
    </span>
  );
}

function focusInvalid(el: HTMLElement | null) {
  if (!el) return;
  el.scrollIntoView({behavior: 'smooth', block: 'center'});
  el.focus();
}

function App() {
  const [publicLanding,setPublicLanding]=useState<boolean|null>(null);
  useEffect(()=>{
    const controller=new AbortController();
    fetch('/api/v1/public/config',{signal:controller.signal})
      .then(r=>r.json())
      .then(r=>{if(!controller.signal.aborted)setPublicLanding(Boolean(r.data?.public_landing))})
      .catch(()=>{if(!controller.signal.aborted)setPublicLanding(false)});
    return()=>controller.abort();
  },[]);
  const path = usePath();
  useEffect(() => {
    persistDefaultLanguage();
    if ('serviceWorker' in navigator) navigator.serviceWorker.register('/sw.js').catch(() => {});
  }, []);
  const [user, setUser] = useState<User | null>(null);
  const authGen = useRef(0);
  const activeUserRef = useRef<User | null>(null);
  useEffect(() => {
    activeUserRef.current = user;
  }, [user]);
  const [loading, setLoading] = useState(true);
  const [online, setOnline] = useState(navigator.onLine);
  const [pending, setPending] = useState(0);
  const [notice, setNotice] = useState<{text: string; error?: boolean} | null>(null);
  const [syncNotice, setSyncNotice] = useState('');
  const [ready, setReady] = useState(false);
  const [tick, setTick] = useState(0);
  const [activeSiteName, setActiveSiteName] = useState('');
  const reload = () => setTick((x) => x + 1);
  useEffect(() => {
    if (!user) return;
    let active = true;
    void cachedUser().then(cached => {
      if (active && cached?.id === user.id && JSON.stringify(cached.memberships) !== JSON.stringify(user.memberships)) setUser({...user, memberships: cached.memberships});
    });
    return () => {active = false};
  }, [tick, user]);

  useEffect(() => {
    if (!user) return;
    let active = true;
    const refresh = async () => {
      if (!navigator.onLine || await readMeta('sync-pause:' + user.id).catch(() => true)) return;
      try {
        const fresh = await getSession();
        if (!active || fresh.id !== user.id) return;
        await cacheUser(fresh);
        if (active && JSON.stringify(fresh.memberships) !== JSON.stringify(user.memberships)) setUser(fresh);
      } catch (error) {
        if (active && error instanceof ApiError && error.status === 401) {
          await pauseForSignIn(user.id, error.message);
          if (active) setSyncNotice(error.message);
        }
        if (active && error instanceof ApiError && error.status === 403) {
          const denied = {...user, memberships: []};
          await cacheUser(denied);
          if (active) {setUser(denied); setSyncNotice(error.message)}
        }
      }
    };
    window.addEventListener('focus', refresh);
    window.addEventListener('online', refresh);
    const timer = setInterval(refresh, 60000);
    return () => {active = false; clearInterval(timer); window.removeEventListener('focus', refresh); window.removeEventListener('online', refresh)};
  }, [user]);

  const previousPath = useRef(path);
  useEffect(() => {
    const title = document.querySelector('h1,h2')?.textContent;
    document.title = title ? title + ' | SHIELD' : 'SHIELD';
    if (!loading && previousPath.current !== path) {
      document.getElementById('main')?.focus({preventScroll: true});
    }
    previousPath.current = path;
  }, [path, loading]);

  useEffect(() => {
    const update = () => {
      setOnline(navigator.onLine);
      reload();
    };
    addEventListener('online', update);
    addEventListener('offline', update);
    syncEvents.addEventListener('change', reload);
    return () => {
      removeEventListener('online', update);
      removeEventListener('offline', update);
      syncEvents.removeEventListener('change', reload);
    };
  }, []);

  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const cfg = await authConfig();
        if (!active) return;
        const bearer = cfg.mode === 'supabase' ? await authorization().catch(() => undefined) : undefined;
        if (!active) return;
        const authenticated = cfg.mode === 'supabase' ? Boolean(bearer) : await getSessionStatus();
        if (!active) return;
        if (!authenticated) {
          const cached = await cachedUser();
          if (active) setUser(cached);
          return;
        }
        const u = await getSession();
        if (!active) return;
        const cached = await cachedUser();
        if (!active) return;
        if (await db.outbox.filter((op) => op.owner !== u.id).count()) {
          if (!active) return;
          await post('/session/logout', {});
          if (!active) return;
          setUser(cached);
          setNotice({
            text: 'A different actor has pending evidence on this device. Sign in as the original author.',
            error: true,
          });
        } else {
          authGen.current += 1;
          setUser(u);
          await cacheUser(u);
        }
      } catch (error) {
        if (!active) return;
        const cached = await cachedUser();
        if (!active) return;
        if (error instanceof ApiError && error.status === 403) {
          const denied = cached ? {...cached, memberships: []} : null;
          if (denied) await cacheUser(denied);
          if (!active) return;
          setUser(denied);
          setNotice({text: error.message, error: true});
        } else setUser(cached);
      } finally {
        if (active) setLoading(false);
      }
    })();
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    if (!user) return;
    let active = true;
    let expiry: ReturnType<typeof setTimeout> | undefined;
    db.outbox
      .where('owner')
      .equals(user.id)
      .count()
      .then((count) => {
        if (active) setPending(count);
      })
      .catch(() => {
        if (active) setNotice({text: t('error.storage'), error: true});
      });
    Promise.all([readMeta('config:' + user.id), offlineShellReady()])
      .then(([config, shell]) => {
        if (!active) return;
        const remaining = config ? new Date(config.expires_at).getTime() - Date.now() : 0;
        setReady(shell && remaining > 0);
        if (shell && remaining > 0) expiry = setTimeout(() => setReady(false), Math.min(remaining, 2147483647));
      })
      .catch(() => {
        if (active) setReady(false);
      });
    return () => {
      active = false;
      clearTimeout(expiry);
    };
  }, [user, tick]);

  useEffect(() => {
    const fn = () => reload();
    navigator.serviceWorker?.addEventListener('controllerchange', fn);
    return () => navigator.serviceWorker?.removeEventListener('controllerchange', fn);
  }, []);

  useEffect(() => {
    if (!user) return;
    let active = true;
    const reconnect = () => {
      if (navigator.onLine) {
        void syncAll(user.id, false)
          .then(async () => {
            if (!(await readMeta('sync-pause:' + user.id)) && active) setSyncNotice('');
          })
          .catch((e) => {
            if (active && e instanceof ApiError && [401, 403].includes(e.status)) setSyncNotice(e.message);
          });
      }
    };
    addEventListener('online', reconnect);
    const timer = setInterval(reconnect, 15000);
    return () => {
      active = false;
      clearInterval(timer);
      removeEventListener('online', reconnect);
    };
  }, [user]);

  useEffect(() => {
    if (loading || (path==='/' && publicLanding===null)) return;
    if (path === '/' || path === '/app' || path === '/dashboard') {
      go(user ? defaultRoute(user) : path==='/'&&publicLanding ? '/about' : '/login');
    }
  }, [path, user, loading,publicLanding]);

  const signIn = async (u: User) => {
    if (await db.outbox.filter((op) => op.owner !== u.id).count()) {
      await post('/session/logout', {});
      throw new Error('This device has unsent evidence. Sign in as its original author before switching accounts.');
    }
    authGen.current += 1;
    activeUserRef.current = u;
    await cacheUser(u);
    await resumeSync(u.id);
    setUser(u);
    setNotice(null);
    setSyncNotice('');
    setActiveSiteName('');
    await prepare(u).catch(() =>
      setNotice({text: 'Signed in. Field preparation could not finish; retry while connected.', error: false}),
    );
    reload();
    go(defaultRoute(u));
  };

  const signingOut = useRef(false);
  const signOut = async () => {
    if (signingOut.current) return;
    if (user && (await db.outbox.where('owner').equals(user.id).count())) {
      setNotice({
        text: 'Pending evidence remains on this device. Sync it before signing out; it will not be transferred to another actor.',
        error: false,
      });
      return;
    }
    if (!mayLeavePage()) return;
    signingOut.current = true;
    try {
      let localOnly = false;
      if (!navigator.onLine) {
        localOnly = true;
        await clearProviderSession().catch(() => {});
      } else {
        try {
          await post('/session/logout', {});
        } catch (e) {
          if (!(e instanceof ApiError && (e.status === 401 || e.status === 0 || e.status === 403 || e.status >= 500))) throw e;
          localOnly = e.status !== 401;
          await clearProviderSession().catch(() => {});
        }
      }
      if (user && (await db.outbox.where('owner').equals(user.id).count())) {
        setNotice({
          text: 'Pending evidence remains on this device. Sync it before signing out; it will not be transferred to another actor.',
          error: false,
        });
        return;
      }
      authGen.current += 1;
      activeUserRef.current = null;
      await db.meta.delete('actor');
      commitLeavingPage();
      setUser(null);
      setSyncNotice('');
      setActiveSiteName('');
      setNotice(
        localOnly
          ? {text: 'Signed out on this device. Any server session will expire on its own.', error: false}
          : null,
      );
      go('/login');
    } catch (e) {
      setNotice({text: (e as Error).message, error: true});
    } finally {
      signingOut.current = false;
    }
  };

  const runSync = async () => {
    if (!user) return;
    try {
      setNotice(null);
      await syncAll(user.id);
      setSyncNotice('');
      reload();
    } catch (e) {
      setNotice({text: (e as Error).message, error: true});
    }
  };

  const doPrepare = async () => {
    if (!user) return;
    try {
      await prepare(user);
      setNotice({
        text: 'Offline shell, configuration and allowed tasks prepared. Browser data clearing can still remove unsent work.',
        error: false,
      });
      reload();
    } catch (e) {
      setNotice({text: (e as Error).message, error: true});
    }
  };

  const isReviewer = can(user, 'case.review');
  const isField = can(user, 'field.sync');
  const canReport = can(user, 'report.create');
  const hasTasks = can(user, 'task.assigned');
  const isAdmin = can(user, 'access.manage');
  const canSettings = can(user, 'settings.read') || can(user, 'settings.approve');

  if (loading) {
    return (
      <div className="boot">
        <Shield size={40} aria-hidden="true" />
        <p>Opening SHIELD…</p>
      </div>
    );
  }

  const publicPage = path === '/help' || path === '/privacy' || (path === '/about' && publicLanding===true);
  const tail = (prefix: string) => {
    if (!path.startsWith(prefix)) return '';
    const id = path.slice(prefix.length);
    return id && !id.includes('/') ? id : '';
  };
  const reportId = tail('/app/reports/');
  const taskId = tail('/app/tasks/');
  const caseId = tail('/console/cases/');

  const loginLinks = (
    <>
      <Link to="/help">Need help?</Link>
      <Link to="/privacy">Privacy &amp; demo notice</Link>
    </>
  );

  let content: React.ReactNode;
  if (publicPage) {
    content = path === '/about' ? <PublicExplanation/> : <InfoPage privacy={path === '/privacy'} />;
  } else if (path === '/auth/callback') {
    content = <AuthCallback onLogin={signIn} />;
  } else if (path === '/login' || !user) {
    content = (
      <Login
        onLogin={signIn}
        links={loginLinks}
        currentUser={user}
        onContinue={user ? () => go(defaultRoute(user)) : undefined}
      />
    );
  } else if (path === '/account/security' && user) {
    const gen = authGen.current;
    const expectedUserId = user.id;
    content = (
      <AccountSecurity
        key={user.id}
        onSession={async (u) => {
          if (authGen.current !== gen || signingOut.current || u.id !== expectedUserId) return;
          await cacheUser(u);
          if (authGen.current !== gen || signingOut.current) {
            if (!signingOut.current && activeUserRef.current) await cacheUser(activeUserRef.current);
            else await db.meta.delete('actor');
            return;
          }
          setUser(u);
        }}
      />
    );
  } else if (!isField && !isReviewer && !isAdmin && !canSettings) {
    content = (
      <div className="reading">
        <Heading
          title="Access not configured"
          sub="Your account does not have an operational site role."
        />
        <Notice>
          Contact your project coordinator to assign your site membership. Admin status alone cannot
          review or approve cases.
        </Notice>
        <Link to="/help" className="button">
          Open Help
        </Link>
      </div>
    );
  } else if ((path === '/console/access' && isAdmin) || (path === '/console/settings' && canSettings)) {
    content = <AccessWorkspace key={user.id + path} user={user} settings={path === '/console/settings'} onSiteChange={setActiveSiteName} />;
  } else if (path === '/app/report' && canReport) {
    content = <Capture key={user.id} user={user} onSaved={reload} />;
  } else if (path === '/app/reports' && isField) {
    content = <OwnList user={user} tick={tick} />;
  } else if (reportId && isField) {
    content = <Receipt id={reportId} user={user} tick={tick} onSync={runSync} />;
  } else if (path === '/app/sync' && isField) {
    content = <Sync user={user} tick={tick} onSync={runSync} onPrepare={doPrepare} />;
  } else if (path === '/app/tasks' && hasTasks) {
    content = <Tasks user={user} tick={tick} />;
  } else if (taskId && hasTasks) {
    content = <TaskDetail key={path} user={user} id={taskId} onSaved={reload} />;
  } else if (path === '/console/exports' && user && can(user,'export.create')) {
    content = <Exports user={user}/>;
  } else if (path === '/console/map' && user && sitesFor(user,'case.review').some(m=>m.features?.observation_map)) {
    content = <ObservationMap user={user}/>;
  } else if (path === '/console/review' && isReviewer) {
    content = <Queue user={user} onSiteChange={setActiveSiteName} />;
  } else if (caseId && isReviewer) {
    content = <CaseDetail key={path} user={user} id={caseId} />;
  } else {
    content = (
      <div className="reading">
        <Heading
          title="This page is not available"
          sub="Use the workspace your account is authorized to access."
        />
        <Link to={defaultRoute(user)} className="button">
          Open my workspace
        </Link>
      </div>
    );
  }

  const consoleView = Boolean((isReviewer || isAdmin || canSettings) && path.startsWith('/console'));
  const fieldShell = Boolean(user && isField && !consoleView && path !== '/login');
  const operationalMembership =
    user?.memberships.find((m) => m.role !== 'tenant_admin') || user?.memberships[0];
  const scopeSite = (consoleView && activeSiteName) || operationalMembership?.site_name || 'No operational membership';
  const showFooter = publicPage || (!user && path !== '/login');

  return (
    <PathContext.Provider value={path}>
    <div className={consoleView ? 'layout console' : fieldShell ? 'layout field-shell' : 'layout'}>
      <a className="skip-link" href="#main">
        Skip to main content
      </a>
      <div className="demo-strip" role="region" aria-label="Demonstration notice">
        Synthetic demonstration · no live sponsor response · photos are not AQI measurements
      </div>
      <header className="app-header">
        <Link to={user ? defaultRoute(user) : '/login'} className="logo">
          <Shield size={28} aria-hidden="true" />
          <span>
            SHIELD<small>Field evidence. Accountable response.</small>
          </span>
        </Link>
        <div className="header-tools">
          <span className="language" aria-label="Language: English (reviewed Odia planned for pilot)">
            English
          </span>
          {user && (
            <>
              <Link to="/account/security">Account security</Link>
              <span className={'connection ' + (!online ? 'offline' : '')}>
                {online ? 'Connected' : 'Offline'} · {pending} pending
              </span>
              <button type="button" className="icon-button" onClick={signOut} aria-label="Sign out">
                <LogOut size={19} aria-hidden="true" />
              </button>
            </>
          )}
        </div>
      </header>
      {user && (
        <div className="scope-bar" role="region" aria-label="Workspace scope">
          <span>{scopeSite}</span>
          <span>{user.display_name} · {[...new Set(user.memberships.map(m => roleLabels[m.role] || m.role))].join(', ')}</span>
          {(isReviewer || isAdmin || canSettings) && isField && <Link to={consoleView ? (hasTasks ? '/app/tasks' : '/app/report') : isReviewer ? '/console/review' : isAdmin ? '/console/access' : '/console/settings'}>{consoleView ? 'Open field workspace' : 'Open console workspace'}</Link>}
        </div>
      )}
      {consoleView && (
        <aside className="console-nav" aria-label="Review workspace">
          <p>{path.startsWith('/console/access') || path.startsWith('/console/settings') ? 'Access workspace' : 'Review workspace'}</p>
          {isReviewer && <Link to="/console/review">
            <ListChecks size={18} aria-hidden="true" />
            <span>Review queue</span>
          </Link>}
          {user && can(user,'export.create') && <Link to="/console/exports"><FileText size={18}/><span>Exports</span></Link>}
          {user && sitesFor(user,'case.review').some(m=>m.features?.observation_map) && <Link to="/console/map"><MapPin size={18}/><span>Map</span></Link>}
          {isAdmin && <Link to="/console/access"><LockKeyhole size={18} aria-hidden="true" /><span>Access</span></Link>}
          {canSettings && <Link to="/console/settings"><Shield size={18} aria-hidden="true" /><span>Settings</span></Link>}
          <Link to="/help">
            <FileText size={18} aria-hidden="true" />
            <span>Help</span>
          </Link>
          <Link to="/privacy">
            <LockKeyhole size={18} aria-hidden="true" />
            <span>Privacy</span>
          </Link>
          <div className="nav-foot">
            <LockKeyhole size={18} aria-hidden="true" />
            <p>
              Authorized site only.
              <br />
              Independent closure required.
            </p>
          </div>
        </aside>
      )}
      {fieldShell && (
        <nav className="field-nav" aria-label="Field workspace">
          <p className="field-nav-heading">Field workspace</p>
          {hasTasks && (
            <Link to="/app/tasks">
              <ListChecks size={20} aria-hidden="true" />
              <span>My tasks</span>
            </Link>
          )}
          {canReport && (
            <Link to="/app/report">
              <FilePlus2 size={20} aria-hidden="true" />
              <span>Report</span>
            </Link>
          )}
          <Link to="/app/reports">
            <FileText size={20} aria-hidden="true" />
            <span>My reports</span>
          </Link>
          <Link to="/app/sync">
            <RefreshCw size={20} aria-hidden="true" />
            <span>Sync</span>
            {pending > 0 && <b>{pending}</b>}
          </Link>
          <Link to="/help">
            <AlertCircle size={20} aria-hidden="true" />
            <span>Help</span>
          </Link>
        </nav>
      )}
      <main className={consoleView || fieldShell ? 'console-main' : ''} id="main" tabIndex={-1}>
        {notice && (
          <Notice error={Boolean(notice.error)}>
            {notice.text}{' '}
            {user && path !== '/login' && <Link to="/login">Reauthenticate if needed</Link>}
          </Notice>
        )}
        {syncNotice && (
          <Notice>
            {syncNotice} <Link to="/login">Sign in as the original author</Link>
          </Notice>
        )}
        {!online && (
          <Notice>
            Local field capture remains available after preparation. Server receipts and final
            reviewer decisions require connectivity.
          </Notice>
        )}
        {fieldShell && !publicPage && (
          <FieldReadiness
            owner={user!.id}
            ready={ready}
            tick={tick}
            showTasks={Boolean(hasTasks)}
            onPrepare={doPrepare}
          />
        )}
        {content}
      </main>
      {showFooter && (
        <footer>
          <Link to="/privacy">Privacy</Link>
          <Link to="/help">Help &amp; safe capture</Link>
        </footer>
      )}
    </div>
    </PathContext.Provider>
  );
}


function Heading({title, sub, children}: {title: string; sub?: string; children?: React.ReactNode}) {
  useEffect(() => {
    document.title = title + ' | SHIELD';
  }, [title]);
  return (
    <div className="page-heading">
      <div>
        <h1>{title}</h1>
        {sub && <p>{sub}</p>}
      </div>
      {children}
    </div>
  );
}

function AuthCallback({onLogin}: {onLogin: (u: User) => Promise<void>}) {
  const [error, setError] = useState('');
  const [invitation,setInvitation]=useState<{email:string;role:string;site_name:string;csrf_token:string}|null>(null);
  const [accepting,setAccepting]=useState(false);
  const exchangePromise = useRef<Promise<{kind: 'invite'; preview: {email: string; role: string; site_name: string; csrf_token: string}} | {kind: 'session'; user: User}> | null>(null);
  const mounted = useRef(false);
  useEffect(() => {
    let active = true;
    mounted.current = true;
    if (!exchangePromise.current) {
      const params=new URLSearchParams(location.search);
      const code=params.get('code');const isInvite=params.get('type')==='invite';
      const tokenHash=params.get('token_hash');
      history.replaceState({}, '', location.pathname);
      exchangePromise.current = (async () => {
        let exchanged = false;
        try {
          if (!code && !isInvite) throw new Error('The sign-in link is missing or expired. Start sign-in again in this browser.');
          const client = await authClient();
          if (!client) throw new Error('Hosted sign-in is not configured.');
          let result;
          if(code)result=await client.auth.exchangeCodeForSession(code);
          else if(tokenHash)result=await client.auth.verifyOtp({token_hash:tokenHash,type:'invite'});
          else if(isInvite&&(await client.auth.getSession()).data.session)result={error:null};
          else throw new Error('This invitation link is incomplete. Ask your coordinator to send it again.');
          if (result.error) {
            throw new Error('This sign-in link expired or belongs to another browser. Start sign-in again.');
          }
          exchanged = true;
          if (!mounted.current) {
            await clearProviderSession().catch(() => {});
            throw new Error('Sign-in was interrupted.');
          }
          if(isInvite){
            const preview=(await api('/invitations/preview')).data;
            if(!mounted.current){await clearProviderSession().catch(()=>{});throw new Error('Sign-in was interrupted.');}
            return {kind:'invite' as const,preview};
          }
          let sessionUser;
          try{sessionUser=await getSession()}catch(error){
            if(error instanceof ApiError&&error.status===403){let preview;try{preview=(await api('/invitations/preview')).data}catch{}if(preview){return {kind:'invite' as const,preview};}}
            throw error;
          }
          if (!mounted.current) {
            await clearProviderSession().catch(() => {});
            throw new Error('Sign-in was interrupted.');
          }
          return {kind:'session' as const,user:sessionUser};
        } catch (e) {
          if (exchanged) await clearProviderSession().catch(() => {});
          throw e;
        }
      })();
    }
    void exchangePromise.current
      .then(async (outcome) => {
        if (!active) return;
        if (outcome.kind === 'invite') setInvitation(outcome.preview);
        else await onLogin(outcome.user);
      })
      .catch((e) => {
        if (active) setError((e as Error).message);
      });
    return () => {
      active = false;
      mounted.current = false;
    };
  }, []);
  return (
    <div className="reading">
      <Heading
        title={error ? 'Sign-in needs attention' : invitation ? 'Accept site invitation' : 'Completing sign-in'}
        sub="Your saved observations remain on this device."
      />
      {error ? (
        <>
          <Notice error>{error}</Notice>
          <Link to="/login" className="button">
            Return to sign in
          </Link>
        </>
      ) : invitation ? <section className="panel"><p>Verified recipient: <strong>{invitation.email}</strong></p><p>Site: {invitation.site_name} · Role: {roleLabels[invitation.role]}</p><p>Continue only if this is your email and the site access you expect. This does not transfer another person’s saved evidence.</p><button className="button" disabled={accepting} onClick={async()=>{setAccepting(true);try{setCsrf(invitation.csrf_token);await post('/invitations/accept',{});await onLogin(await getSession())}catch(error){setError((error as Error).message);await clearProviderSession().catch(()=>{})}finally{setAccepting(false)}}}>{accepting?'Accepting invitation…':'Accept invitation and continue'}</button><button className="button secondary" disabled={accepting} onClick={async()=>{await clearProviderSession().catch(()=>{});go('/login')}}>Cancel invitation sign-in</button></section> : (
        <p role="status">Verifying your account and permitted workspace…</p>
      )}
    </div>
  );
}

function InfoPage({privacy}: {privacy: boolean}) {
  return (
    <article className="reading">
      <Link to="/app" className="back">
        <ArrowLeft size={16} aria-hidden="true" />
        My workspace
      </Link>
      <Heading
        title={privacy ? 'Privacy & evidence boundaries' : 'Help for safe field work'}
        sub="Cached guidance · English baseline · synthetic demonstration"
      />
      {privacy ? (
        <>
          <h2>Only the facts needed for a response</h2>
          <p>
            SHIELD stores an event category, observation time, a location or landmark, optional
            note and optional photos. Name, phone, health histories and Aadhaar are not part of the
            report form.
          </p>
          <h2>Who can see what</h2>
          <p>
            Reporters see their own receipts. Assigned staff receive permitted task facts.
            Reviewers see their authorized site. Private photos are served through short-lived,
            session-authorized links. Admin status does not grant closure authority.
          </p>
          <h2>Saved here is different from received</h2>
          <p>
            A local save is stored on this device, not a notification to an authority. Browser data
            clearing, eviction or device loss can remove unsent records. This demo uses single-actor
            device access; local storage is not protection against a compromised device.
          </p>
          <h2>Demonstration data and claims</h2>
          <p>
            All demo sites and accounts are fictional. No sponsor is claimed to be operating a live
            response. Photos guide inspection; they do not establish AQI, legal violations or
            health outcomes. Reviewed Odia and a real privacy/retention/grievance process are pilot
            gates.
          </p>
        </>
      ) : (
        <>
          <h2>Only capture when safe</h2>
          <p>
            Stay away from active haul roads and restricted property. Do not use SHIELD while
            driving or photograph drivers closely. A photo is optional; choose no photo whenever
            capture is unsafe.
          </p>
          <h2>Location or camera permission denied?</h2>
          <p>
            Choose gallery or no photo. Enter a landmark if GPS is unavailable or inaccurate. Keep
            the uncertainty visible; do not invent coordinates.
          </p>
          <h2>Prepare before leaving connectivity</h2>
          <p>
            Sign in online and choose Prepare for field. Wait for offline readiness. Assigned tasks
            are cached with a freshness time. Reconnect and use Sync now to send saved work.
          </p>
          <h2>Pending, rejected or expired sign-in</h2>
          <p>
            Check each item in Sync. A received report can still have a waiting photo. Replace
            rejected images on the receipt. If sign-in expires, authenticate as the original
            author; drafts remain on the device. Stale task decisions need refresh and deliberate
            reconciliation.
          </p>
          <h2>Storage full or interrupted work</h2>
          <p>
            Do not clear browser data while work is unsent. Remove an optional photo or free
            unrelated space and retry. A cannot-save warning means no local receipt was committed.
            Signing out is blocked while queued work remains to prevent accidental actor handover.
          </p>
          <h2>Need assistance?</h2>
          <p>
            Ask the person who supplied your invited demo account. This demonstration has no public
            helpdesk or automatic emergency response. English labels are tested; reviewed Odia is a
            pilot requirement.
          </p>
        </>
      )}
      <Link to={privacy ? '/help' : '/privacy'}>
        {privacy ? 'Open safe-capture help' : 'Read privacy notice'}
      </Link>
    </article>
  );
}

function Capture({user, onSaved}: {user: User; onSaved: () => void}) {
  const [draft, setDraft] = useState<Draft>(() => makeDraft(user));
  const [loaded, setLoaded] = useState(false);
  const [step, setStep] = useState(1);
  const [error, setError] = useState('');
  const [fieldErrors, setFieldErrors] = useState<{landmark?: string; observed?: string}>({});
  const [saved, setSaved] = useState('');
  const [busy, setBusy] = useState(false);

  const categoryRef = useRef<HTMLSelectElement>(null);
  const landmarkRef = useRef<HTMLInputElement>(null);
  const observedRef = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (loaded && step === 2) categoryRef.current?.focus();
  }, [loaded, step]);
  const currentDraft = useRef(draft);
  const committed = useRef(false);
  const unsaved = useRef(false);
  const gpsGen = useRef(0);
  useUnsavedWork(unsaved);

  const persist = async (next: Draft) => {
    try {
      await saveDraft(next);
      if (currentDraft.current === next && !committed.current) {
        unsaved.current = false;
        setSaved(t('draft.saved'));
        setError('');
      }
    } catch {
      setSaved('');
      setError(t('error.quota'));
    }
  };

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const id = await readMeta('working:' + user.id);
        const d = id ? await db.drafts.get(id) : null;
        if (cancelled) return;
        if (d && d.owner === user.id && d.state === 'draft') {
          currentDraft.current = d;
          setDraft(d);
        } else {
          const fresh=makeDraft(user);
          let cfg=await readMeta('config:'+user.id+':'+fresh.site_id)||await readMeta('config:'+user.id);
          if((!cfg||cfg.site_id!==fresh.site_id)&&navigator.onLine)cfg=(await api('/bootstrap?site_id='+fresh.site_id)).data;
          if(cancelled)return;
          if(cfg?.site_id===fresh.site_id){fresh.config_revision=cfg.config_revision||1;fresh.category_options=cfg.configuration?.categories;fresh.category=fresh.category_options?.[0]?.code||'dust_event'}
          currentDraft.current=fresh;setDraft(fresh);
        }
        setLoaded(true);
      } catch {
        if (!cancelled) {
          setError(t('error.storage'));
          setLoaded(true);
        }
      }
    })();
    return () => {
      cancelled = true;
      gpsGen.current += 1;
    };
  }, [user.id]);

  const change = (x: Partial<Draft>) => {
    if (committed.current) return;
    unsaved.current = true;
    setSaved('');
    const next = {...currentDraft.current, ...x};
    currentDraft.current = next;
    setDraft(next);
    void persist(next);
  };

  const gps = () => {
    setError('');
    setFieldErrors((prev) => ({...prev, landmark: undefined}));
    if (!navigator.geolocation) {
      setError(t('error.location'));
      return;
    }
    const gen = ++gpsGen.current;
    navigator.geolocation.getCurrentPosition(
      (p) => {
        if (gen !== gpsGen.current) return;
        const location = {
          longitude: p.coords.longitude,
          latitude: p.coords.latitude,
          accuracy_m: p.coords.accuracy,
          source: 'device_gps',
        };
        if (!usableLocation(location)) {
          setError(t('error.location'));
          return;
        }
        change({location});
      },
      () => {
        if (gen === gpsGen.current) setError(t('error.location'));
      },
      {timeout: 8000, enableHighAccuracy: false},
    );
  };

  const choosePhotos = (list: FileList | null) => {
    try {
      const files = [...currentDraft.current.files, ...toFiles(list)];
      validatePhotos(files);
      change({files});
      setError('');
    } catch (e) {
      setError((e as Error).message);
    }
  };

  const openGuide = async (path: string) => {
    try {
      const current = currentDraft.current;
      await saveDraft(current);
      if (currentDraft.current === current) unsaved.current = false;
      go(path);
    } catch {
      setSaved('');
      setError(t('error.quota'));
    }
  };

  if (!loaded) {
    return (
      <div className="field-content">
        <Heading title="Report dust" />
        <p>{t('report.recovering')}</p>
      </div>
    );
  }

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError('');
    setFieldErrors({});
    const fields = new FormData(e.currentTarget as HTMLFormElement);
    const landmarkVal = String(fields.get('landmark_text') ?? draft.landmark_text);
    const descriptionVal = String(fields.get('description') ?? draft.description);
    const current = {
      ...currentDraft.current,
      landmark_text: landmarkVal,
      description: descriptionVal,
    };

    const nextFieldErrors: {landmark?: string; observed?: string} = {};
    if (!current.observed_at || Number.isNaN(new Date(current.observed_at).getTime())) {
      nextFieldErrors.observed = 'Enter a valid observation date and time.';
    } else if (new Date(current.observed_at).getTime() > Date.now() + 86400000) {
      nextFieldErrors.observed = t('error.time');
    }
    if (!usableLocation(current.location) && !landmarkVal.trim()) {
      nextFieldErrors.landmark = t('error.requiredLocation');
    }
    if (nextFieldErrors.observed || nextFieldErrors.landmark) {
      setFieldErrors(nextFieldErrors);
      setError(nextFieldErrors.landmark || nextFieldErrors.observed || t('error.fields'));
      focusInvalid(nextFieldErrors.observed ? observedRef.current : landmarkRef.current);
      return;
    }

    setBusy(true);
    try {
      if (!can(user, 'report.create', current.site_id)) throw new Error('Reporting access is no longer active for this site. Keep the draft and contact your coordinator.');
      await queueReport(current);
      committed.current = true;
      unsaved.current = false;
      onSaved();
      go('/app/reports/' + current.id);
    } catch (err) {
      setSaved('');
      const msg = (err as Error).name === 'QuotaExceededError' ? t('error.quota') : (err as Error).message;
      setError(msg);
      if (msg === t('error.requiredLocation')) {
        setFieldErrors({landmark: msg});
        focusInvalid(landmarkRef.current);
      }
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="field-content">
      <Heading title={t('report.title')} sub={t('report.guidance')} />
      <div className="steps" aria-label="Report stages">
        <span className={step === 1 ? 'current' : 'done'} aria-current={step === 1 ? 'step' : undefined}>
          {t('report.photoStage')}
        </span>
        <span className={step === 2 ? 'current' : ''} aria-current={step === 2 ? 'step' : undefined}>
          {t('report.factsStage')}
        </span>
        <span>{t('report.receiptStage')}</span>
      </div>
      {error && <Notice error>{error}</Notice>}
      <form onSubmit={submit} noValidate className="panel capture-form">
        <label>Reporting site
          <select value={draft.site_id} onChange={async e => {const site=e.target.value;try{let cfg=await readMeta('config:'+user.id+':'+site);if(navigator.onLine)cfg=(await api('/bootstrap?site_id='+site)).data;if(!cfg)throw new Error('Connect and prepare this site before switching.');await putMeta('config:'+user.id+':'+site,cfg);change({site_id:site,config_revision:cfg.config_revision||1,category_options:cfg.configuration?.categories,category:cfg.configuration?.categories?.[0]?.code||'dust_event'})}catch(error){setError((error as Error).message)}}} disabled={busy}>
            {sitesFor(user, 'report.create').map(m => <option key={m.site_id} value={m.site_id}>{m.site_name}</option>)}
          </select>
        </label>
        {!can(user, 'report.create', draft.site_id) && <Notice error>This saved draft belongs to a site where your reporting access is no longer active. Keep the draft and contact your coordinator.</Notice>}
        {step === 1 ? (
          <>
            <div className="capture-intro">
              <Camera size={32} aria-hidden="true" />
              <h2>{t('capture.title')}</h2>
              <p>{t('capture.limits')}</p>
            </div>
            <Photos files={draft.files} onChange={(files) => change({files})} />
            <label className="upload-target">
              {t('capture.choose')}
              <input
                type="file"
                accept="image/jpeg,image/png"
                multiple
                onChange={(e) => {
                  choosePhotos(e.target.files);
                  e.target.value = '';
                }}
              />
            </label>
            <div className="form-actions">
              <button type="button" className="button primary" onClick={() => setStep(2)}>
                {t('action.continue')}
              </button>
              <button
                type="button"
                className="button"
                onClick={() => {
                  change({files: []});
                  setStep(2);
                }}
              >
                {t('action.skipPhoto')}
              </button>
            </div>
          </>
        ) : (
          <>
            <label>
              {t('report.category')}
              <select
                ref={categoryRef}
                autoFocus
                value={draft.category}
                onChange={(e) => change({category: e.target.value})}
              >
                {(draft.category_options||[{code:'dust_event',label:t('report.dust')},{code:'road_condition',label:t('report.road')},{code:'other',label:t('report.other')}]).map(c=><option key={c.code} value={c.code}>{c.label}</option>)}
              </select>
            </label>

            <div className="field-group">
              <div className="field-head">
                <label htmlFor="capture-observed">{t('report.observed')}</label>
                <span className="required" aria-hidden="true">{t('report.required')}</span>
              </div>
              <input
                id="capture-observed"
                ref={observedRef}
                type="datetime-local"
                required
                value={localDate(draft.observed_at)}
                aria-invalid={Boolean(fieldErrors.observed) || undefined}
                aria-describedby={fieldErrors.observed ? 'capture-observed-error' : undefined}
                onChange={(e) => {
                  if (fieldErrors.observed) setFieldErrors((prev) => ({...prev, observed: undefined}));
                  if (!e.target.value) {
                    change({observed_at: ''});
                    return;
                  }
                  const d = new Date(e.target.value);
                  if (!Number.isNaN(d.getTime())) change({observed_at: d.toISOString()});
                }}
              />
              <FieldError id="capture-observed-error" message={fieldErrors.observed} />
            </div>

            <div className="location-block">
              <div>
                <h2>{t('report.where')}</h2>
                <p>{t('report.locationFallback')}</p>
              </div>
              <button className="button" type="button" onClick={gps}>
                <MapPin size={17} aria-hidden="true" />
                {t('action.gps')}
              </button>
            </div>
            {draft.location && (
              <Notice>
                Approximate device location ±{Math.round(draft.location.accuracy_m)} m. Source: GPS.{' '}
                <button
                  type="button"
                  onClick={() => {
                    gpsGen.current++;
                    change({location: undefined});
                  }}
                >
                  {t('action.removeLocation')}
                </button>
              </Notice>
            )}

            <label htmlFor="capture-landmark">
              {t('report.landmark')}{' '}
              {!draft.location && <span className="required">{t('report.landmarkRequired')}</span>}
              <input
                id="capture-landmark"
                ref={landmarkRef}
                key={draft.id + ':landmark'}
                name="landmark_text"
                defaultValue={draft.landmark_text}
                maxLength={500}
                aria-invalid={Boolean(fieldErrors.landmark) || undefined}
                aria-describedby={fieldErrors.landmark ? 'capture-landmark-error' : undefined}
                onInput={(e) => {
                  if (fieldErrors.landmark) setFieldErrors((prev) => ({...prev, landmark: undefined}));
                  change({landmark_text: e.currentTarget.value});
                }}
                placeholder={t('report.landmarkExample')}
              />
              <FieldError id="capture-landmark-error" message={fieldErrors.landmark} />
            </label>

            <label>
              {t('report.note')} <span className="optional">{t('report.optional')}</span>
              <textarea
                key={draft.id + ':note'}
                name="description"
                rows={4}
                maxLength={2000}
                defaultValue={draft.description}
                onInput={(e) => change({description: e.currentTarget.value})}
              />
            </label>

            <Photos files={draft.files} onChange={(files) => change({files})} />
            <p className="small">
              {t('report.limits')}{' '}
              <a
                href="/privacy"
                onClick={(e) => {
                  e.preventDefault();
                  void openGuide('/privacy');
                }}
              >
                {t('report.privacy')}
              </a>
            </p>
            <div className="form-actions">
              <button type="submit" className="button primary" disabled={busy}>
                {busy ? t('report.saving') : t('action.saveReport')}
              </button>
              <button type="button" className="button" onClick={() => setStep(1)}>
                {t('action.backPhoto')}
              </button>
            </div>
          </>
        )}
        <p className="save-state" aria-live="polite">
          {saved || t('report.savingEdits')}
        </p>
        <a
          href="/help"
          className="small"
          onClick={(e) => {
            e.preventDefault();
            void openGuide('/help');
          }}
        >
          {t('help.safeCapture')}
        </a>
      </form>
    </div>
  );
}

function localDate(s: string) {
  const d = new Date(s);
  if (Number.isNaN(d.getTime())) return '';
  return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
}

function toIso(s: string) {
  const d = new Date(s);
  if (Number.isNaN(d.getTime())) throw new Error('Check the entered date and time.');
  return d.toISOString();
}

function Photos({files, onChange}: {files: LocalFile[]; onChange?: (f: LocalFile[]) => void}) {
  return (
    <div className="photo-list">
      {files.map((f, i) => (
        <div className="photo-item" key={f.id}>
          <BlobImage blob={f.blob} />
          <div>
            <strong>{f.name}</strong>
            <small>
              {Math.round(f.blob.size / 1024)} KB · {text(f.state || 'local')}
            </small>
            {f.error && <p>{f.error}</p>}
          </div>
          {onChange && (
            <button
              type="button"
              aria-label={'Remove photo ' + (i + 1)}
              onClick={() => onChange(files.filter((x) => x.id !== f.id))}
            >
              Remove
            </button>
          )}
        </div>
      ))}
    </div>
  );
}

function BlobImage({blob}: {blob: Blob}) {
  const [url, setUrl] = useState('');
  useEffect(() => {
    const u = URL.createObjectURL(blob);
    setUrl(u);
    return () => URL.revokeObjectURL(u);
  }, [blob]);
  return <img src={url} alt="Local evidence preview" />;
}

function OwnList({user, tick}: {user: User; tick: number}) {
  const [items, setItems] = useState<Draft[]>([]);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  const load = (isActive: () => boolean = () => true) =>
    db.drafts
      .where('owner')
      .equals(user.id)
      .reverse()
      .sortBy('created_at')
      .then((rows) => {
        if (isActive()) setItems(rows);
      })
      .catch(() => {
        if (isActive()) setError(t('error.storage'));
      });

  useEffect(() => {
    let active = true;
    void load(() => active);
    return () => {
      active = false;
    };
  }, [user.id, tick]);

  const refresh = async () => {
    setBusy(true);
    setError('');
    try {
      await refreshOwn(user);
      await load();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="field-content">
      <Heading title="My reports" sub="Your own local records and permitted server dispositions.">
        <button type="button" className="button" disabled={busy} onClick={() => void refresh()}>
          <RefreshCw size={16} aria-hidden="true" />
          {busy ? 'Refreshing…' : 'Refresh'}
        </button>
      </Heading>
      {error && <Notice error>{error}</Notice>}
      {!items.length ? (
        <Empty title="No reports yet" text="Record an observation when it is safe." />
      ) : (
        <div className="record-list">
          {items.map((d) => (
            <Link to={'/app/reports/' + d.id} key={d.id} className="record">
              <div className="record-icon">
                <FileText aria-hidden="true" />
              </div>
              <div>
                <strong>{d.landmark_text || 'Approximate GPS observation'}</strong>
                <p>{time(d.observed_at)}</p>
                <small>Receipt {d.id.slice(0, 8)}</small>
                <div className="tags">
                  <Tag value={d.receipt ? 'received' : d.state} />
                  {d.server?.media?.length ? (
                    d.server.media.map((m: any) => <Tag key={m.id} value={m.state} />)
                  ) : d.files.length ? (
                    <span className="tag">
                      {d.files.length} local photo{d.files.length === 1 ? '' : 's'}
                    </span>
                  ) : (
                    <span className="tag">No photo supplied</span>
                  )}
                  {d.server && <Tag value={d.server.case_status} />}
                </div>
              </div>
              <ChevronRight size={18} aria-hidden="true" />
            </Link>
          ))}
        </div>
      )}
    </div>
  );
}

function Receipt({id, user, tick, onSync}: {id: string; user: User; tick: number; onSync: () => Promise<void>}) {
  const [d, setD] = useState<Draft | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState('');
  const [photoBusy, setPhotoBusy] = useState(false);
  const [refreshBusy, setRefreshBusy] = useState(false);

  const load = (isActive: () => boolean = () => true) =>
    db.drafts
      .get(id)
      .then((x) => {
        if (!isActive()) return;
        setD(x?.owner === user.id ? x : null);
        setLoaded(true);
      })
      .catch(() => {
        if (!isActive()) return;
        setError(t('error.storage'));
        setLoaded(true);
      });

  useEffect(() => {
    let active = true;
    void load(() => active);
    return () => {
      active = false;
    };
  }, [id, user.id, tick]);

  if (!loaded) return <p>Loading own receipt…</p>;
  if (!d) {
    return (
      <>
        {error && <Notice error>{error}</Notice>}
        <Empty
          title="Receipt not available"
          text="This receipt is not in your permitted local records. Refresh My reports while connected."
        />
      </>
    );
  }

  return (
    <div className="field-content">
      <Link to="/app/reports" className="back">
        <ArrowLeft size={16} aria-hidden="true" />
        My reports
      </Link>
      <Heading
        title={d.receipt ? t('receipt.received') : d.state === 'draft' ? 'Draft on this device' : t('receipt.local')}
        sub={
          d.receipt
            ? t('receipt.partial')
            : d.state === 'draft'
              ? 'Continue editing and save this draft before sending.'
              : t('receipt.waiting')
        }
      />
      <div className="panel receipt">
        <div className="receipt-head">
          <CheckCircle2 aria-hidden="true" />
          <div>
            <h2>{d.landmark_text || 'Approximate GPS observation'}</h2>
            <code>{d.id}</code>
          </div>
        </div>
        <div className="facts">
          <Fact label="Observed" value={time(d.observed_at)} />
          <Fact label="Server received" value={d.receipt ? time(d.receipt.received_at) : 'Not received yet'} />
          <Fact label="Delivery" value={d.receipt ? 'Report received' : 'Local only'} />
          <Fact
            label="Case disposition"
            value={d.server ? text(d.server.case_status) : d.receipt ? 'Received; review pending' : 'No server case yet'}
          />
        </div>
        {d.server?.disposition && (
          <Notice>{d.server.disposition}. A reviewed closure is not a statement that air is safe.</Notice>
        )}
        <p>{d.description || 'No additional note.'}</p>
        {d.server?.timeline?.length > 0 && (
          <section className="receipt-timeline" aria-label="Report history">
            <h3>Report history</h3>
            <ol>
              {d.server.timeline.map((event: any) => (
                <li key={event.version}>
                  <span>{text(event.event_type)}</span>
                  <time dateTime={event.occurred_at}>{time(event.occurred_at)}</time>
                </li>
              ))}
            </ol>
          </section>
        )}
        <h3>Photos</h3>
        <Photos files={d.files} />
        {d.server?.media?.map((m: any) => (
          <div key={m.id} className="media-line">
            <span>{text(m.purpose)}</span>
            <Tag value={m.state} />
          </div>
        ))}
        {!d.files.length && !d.server?.media?.length && <p>No photo supplied. A source photo is optional.</p>}
        {d.files.some((f) => ['rejected', 'expired'].includes(f.state || '')) && (
          <label>
            Replace rejected or expired photos
            <input
              type="file"
              accept="image/jpeg,image/png"
              multiple
              disabled={photoBusy}
              onChange={(e) => {
                if (!e.target.files?.length) return;
                setPhotoBusy(true);
                void replacePhotos(d, toFiles(e.target.files))
                  .then(() => load())
                  .catch((err) => setError(err.message))
                  .finally(() => setPhotoBusy(false));
              }}
            />
          </label>
        )}
        {error && <Notice error>{error}</Notice>}
        <div className="form-actions">
          {d.state === 'draft' ? (
            <button
              type="button"
              className="button primary"
              onClick={() =>
                putMeta('working:' + user.id, d.id)
                  .then(() => go('/app/report'))
                  .catch((err) => setError(err.message))
              }
            >
              Continue editing
            </button>
          ) : (
            <button type="button" className="button primary" disabled={photoBusy} onClick={onSync}>
              {photoBusy ? 'Saving replacement photos…' : 'Sync now'}
            </button>
          )}
          <button
            type="button"
            className="button"
            disabled={refreshBusy}
            onClick={() => {
              setRefreshBusy(true);
              setError('');
              void refreshOwn(user)
                .then(() => load())
                .catch((err) => setError(err.message))
                .finally(() => setRefreshBusy(false));
            }}
          >
            {refreshBusy ? 'Refreshing…' : 'Refresh disposition'}
          </button>
        </div>
        <p className="small">
          Private receipt · last refreshed {d.refreshed_at ? time(d.refreshed_at) : 'not yet'}.{' '}
          <Link to="/help">Delivery help</Link>
        </p>
      </div>
    </div>
  );
}

function Fact({label, value}: {label: string; value: React.ReactNode}) {
  return (
    <div>
      <small>{label}</small>
      <strong>{value}</strong>
    </div>
  );
}

function Empty({title, text: detail}: {title: string; text: string}) {
  return (
    <div className="empty">
      <FileText size={27} aria-hidden="true" />
      <h2>{title}</h2>
      <p>{detail}</p>
    </div>
  );
}

function BlockedClosureRecovery({
  user,
  op,
  disabled,
  onSync,
  onStatus,
  onError,
}: {
  user: User;
  op: any;
  disabled: boolean;
  onSync: () => Promise<void>;
  onStatus: (message: string) => void;
  onError: (message: string) => void;
}) {
  const [note, setNote] = useState(op.closure?.note || '');
  const [exception, setException] = useState(op.closure?.exception_reason || '');
  const [busy, setBusy] = useState(false);
  const isAction = op.payload?.action_type !== undefined;

  useEffect(() => {
    setNote(op.closure?.note || '');
    setException(op.closure?.exception_reason || '');
  }, [op.id, op.closure?.note, op.closure?.exception_reason]);

  return (
    <div className="closure-recovery">
      {op.closure && (
        <details open={op.last_status === 422}>
          <summary>Revise review request details</summary>
          <label>
            Review request note
            <textarea
              value={note}
              maxLength={2000}
              disabled={busy || disabled}
              onChange={(e) => setNote(e.target.value)}
            />
          </label>
          {(isAction || Boolean(op.closure?.exception_reason) || op.last_status === 422) && (
            <label>
              Exception reason (if required)
              <textarea
                value={exception}
                maxLength={2000}
                disabled={busy || disabled}
                onChange={(e) => setException(e.target.value)}
              />
            </label>
          )}
        </details>
      )}
      <div className="form-actions">
        {op.closure && (
          <button
            type="button"
            className="button primary"
            disabled={busy || disabled || !note.trim()}
            onClick={async () => {
              setBusy(true);
              onError('');
              onStatus('');
              try {
                const res = await reconcileClosureRequest(user.id, op.id, {
                  note: note.trim(),
                  exception_reason: exception.trim() ? exception.trim() : null,
                });
                if (res.status === 'retired') {
                  onStatus(
                    `Case already moved to ${text(res.case_status)}; retired the pending review request while keeping your recorded result.`,
                  );
                } else {
                  await onSync();
                }
              } catch (err) {
                onError((err as Error).message);
              } finally {
                setBusy(false);
              }
            }}
          >
            {busy ? 'Refreshing…' : 'Refresh case & retry review request'}
          </button>
        )}
        <button
          type="button"
          className="button secondary"
          disabled={busy || disabled}
          onClick={async () => {
            setBusy(true);
            onError('');
            onStatus('');
            try {
              await discardBlockedClosure(user.id, op.id);
              onStatus('Pending review request dismissed. Your recorded task result remains on the server.');
            } catch (err) {
              onError((err as Error).message);
            } finally {
              setBusy(false);
            }
          }}
        >
          Dismiss pending review request
        </button>
      </div>
    </div>
  );
}

function Sync({
  user,
  tick,
  onSync,
  onPrepare,
}: {
  user: User;
  tick: number;
  onSync: () => Promise<void>;
  onPrepare: () => Promise<void>;
}) {
  const [items, setItems] = useState<any[]>([]);
  const [last, setLast] = useState('');
  const [busy, setBusy] = useState(false);
  const [prepareBusy, setPrepareBusy] = useState(false);
  const [error, setError] = useState('');
  const [status, setStatus] = useState('');
  const [photoBusy, setPhotoBusy] = useState(false);

  useEffect(() => {
    let active = true;
    void db.outbox.where('owner').equals(user.id).toArray().then((rows) => {
      if (active) setItems(rows);
    });
    void readMeta('last-sync:' + user.id).then((val) => {
      if (active) setLast(val);
    });
    return () => {
      active = false;
    };
  }, [tick, user.id]);

  return (
    <div className="field-content">
      <Heading title={t('sync.title')} sub="Local work is retained until its server acknowledgment." />
      {error && <Notice error>{error}</Notice>}
      {status && <Notice>{status}</Notice>}
      <div className="panel sync-summary">
        <div>
          <strong>{items.length} pending operations</strong>
          <p>Last successful sync: {last ? time(last) : 'not yet'}</p>
          <p>Oldest queued: {items.length ? time(items.map((x) => x.created_at).sort()[0]) : 'none'}</p>
        </div>
        <button
          type="button"
          className="button primary"
          disabled={busy || photoBusy}
          onClick={async () => {
            setBusy(true);
            try {
              await onSync();
            } finally {
              setBusy(false);
            }
          }}
        >
          <RefreshCw size={17} aria-hidden="true" />
          {busy ? 'Syncing…' : 'Sync now'}
        </button>
      </div>

      {items.map((op) => (
        <article className="panel sync-item" key={op.id}>
          <div className="row-between">
            <h2>{op.kind === 'report' ? 'Source observation' : 'Task result / review request'}</h2>
            <Tag value={op.state} />
          </div>
          <p className="small">
            Saved {time(op.created_at)} · attempts {op.attempts}
          </p>
          {op.error && <Notice error>{op.error}</Notice>}
          {op.kind === 'result' &&
            !op.result &&
            op.state === 'blocked' &&
            op.files.some((f: LocalFile) => ['rejected', 'expired'].includes(f.state || '')) && (
              <label>
                Replace rejected or expired task proof
                <input
                  type="file"
                  accept="image/jpeg,image/png"
                  multiple
                  disabled={photoBusy}
                  onChange={(e) => {
                    if (!e.target.files?.length) return;
                    setPhotoBusy(true);
                    void replaceResultPhotos(user.id, op.id, toFiles(e.target.files))
                      .then(() => setError(''))
                      .catch((err) => setError(err.message))
                      .finally(() => setPhotoBusy(false));
                  }}
                />
              </label>
            )}
          {op.kind === 'result' && !op.result && op.state === 'blocked' && [409, 422].includes(op.last_status) && (
            <button
              type="button"
              className="button"
              onClick={() =>
                reconcileTaskIntent(user.id, op.id)
                  .then((id) => go('/app/tasks/' + id))
                  .catch((err) => setError(err.message))
              }
            >
              Review and revise saved task intent
            </button>
          )}
          {op.state === 'auth_required' && (
            <p>Automatic sending is paused. Sign in as the original author, then use Sync now.</p>
          )}
          {op.result && <p>Result received. Its separate review request may still be pending.</p>}
          {op.kind === 'result' && op.result && op.state === 'blocked' && (
            <BlockedClosureRecovery
              user={user}
              op={op}
              disabled={busy || photoBusy}
              onSync={onSync}
              onStatus={setStatus}
              onError={setError}
            />
          )}
          <div className="form-actions">
            <Link
              to={op.kind === 'report' ? '/app/reports/' + op.aggregate : '/app/tasks/' + op.task_id}
              className="button"
            >
              Inspect saved work
            </Link>
            {op.state === 'blocked' && (
              <p className="small">
                Refresh current facts and compare with your local intent. This command is retained; it is not
                automatically overwritten or reassigned.
              </p>
            )}
          </div>
        </article>
      ))}

      {!items.length && (
        <Empty
          title="No queued operations"
          text="Your next local report or result will appear here until received."
        />
      )}

      <div className="sync-footer-actions">
        <button
          type="button"
          className="button"
          disabled={prepareBusy}
          onClick={async () => {
            setPrepareBusy(true);
            try {
              await onPrepare();
            } finally {
              setPrepareBusy(false);
            }
          }}
        >
          {prepareBusy ? 'Preparing…' : 'Prepare shell configuration & tasks'}
        </button>
        <p className="small">
          Keep this device’s browser data while records are unsent. First-time login and final reviewer
          decisions need connectivity.
        </p>
        <Link to="/login">Reauthenticate as the original actor</Link>
      </div>
    </div>
  );
}

function Tasks({user, tick}: {user: User; tick: number}) {
  const [items, setItems] = useState<any[]>([]);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  const loadCachedTasks = async (isActive: () => boolean = () => true) => {
    try {
      const cached = await db.tasks.where('owner').equals(user.id).toArray();
      if (isActive()) setItems(cached);
    } catch {
      if (isActive()) setError(t('error.storage'));
    }
  };

  useEffect(() => {
    let active = true;
    void loadCachedTasks(() => active);
    return () => {
      active = false;
    };
  }, [user.id, tick]);

  useEffect(() => {
    let active = true;
    prepare(user)
      .then(() => loadCachedTasks(() => active))
      .catch((e) => {
        if (active) setError(e.message);
      });
    return () => {
      active = false;
    };
  }, [user.id]);

  const refresh = async () => {
    setBusy(true);
    try {
      await prepare(user);
      setItems(await db.tasks.where('owner').equals(user.id).toArray());
      setError('');
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const groups: [string, any[]][] = [
    ['Overdue', []],
    ['Open work', []],
    ['Submitted & completed', []],
  ];
  const now = Date.now();
  for (const item of items) {
    const task = item.data;
    const complete = ['submitted', 'accepted'].includes(task.status);
    groups[complete ? 2 : new Date(task.due_at).getTime() < now ? 0 : 1][1].push(item);
  }
  for (const [, tasks] of groups) {
    tasks.sort((a, b) => a.data.due_at.localeCompare(b.data.due_at) || a.id.localeCompare(b.id));
  }

  return (
    <div className="field-content">
      <Heading title={t('tasks.title')} sub="Assigned work only. Cached facts show their last refresh.">
        <button type="button" className="button" disabled={busy} onClick={() => void refresh()}>
          <RefreshCw size={16} aria-hidden="true" />
          {busy ? 'Refreshing…' : 'Refresh'}
        </button>
      </Heading>
      {error && <Notice error>{error}</Notice>}
      {!items.length ? (
        <Empty
          title="No assigned tasks"
          text="A reviewer will assign permitted work with a named owner and due time."
        />
      ) : (
        groups
          .filter(([, tasks]) => tasks.length)
          .map(([name, tasks]) => (
            <section className="task-group" key={name} aria-label={name}>
              <h2>
                {name}
                <span>{tasks.length}</span>
              </h2>
              <div className="record-list">
                {tasks.map(({data: task, refreshed_at}) => (
                  <Link to={'/app/tasks/' + task.id} className="record" key={task.id}>
                    <div className="record-icon">
                      <ClipboardCheck aria-hidden="true" />
                    </div>
                    <div>
                      <strong>{task.landmark_text || 'Assigned field task'}</strong>
                      <p>
                        {text(task.kind)} · due {time(task.due_at)}
                      </p>
                      <div className="tags">
                        <Tag value={task.status} label={taskStatusLabel(task.kind, task.status)} />
                        {new Date(task.due_at).getTime() < now &&
                          !['submitted', 'accepted'].includes(task.status) && (
                            <span className="tag attention">Overdue</span>
                          )}
                      </div>
                      <small>Refreshed {time(refreshed_at)}</small>
                    </div>
                    <ChevronRight size={18} aria-hidden="true" />
                  </Link>
                ))}
              </div>
            </section>
          ))
      )}
    </div>
  );
}

function TaskDetail({user, id, onSaved}: {user: User; id: string; onSaved: () => void}) {
  const [task, setTask] = useState<any>(null);
  const [form, setForm] = useState({
    finding: 'visible_dust_observed',
    note: '',
    at: localDate(new Date().toISOString()),
    exception: '',
  });
  const [files, setFiles] = useState<LocalFile[]>([]);
  const [error, setError] = useState('');
  const [versionPrompt, setVersionPrompt] = useState('');
  const [fieldErrors, setFieldErrors] = useState<{at?: string; note?: string; exception?: string}>({});
  const [busy, setBusy] = useState(false);
  const [refreshBusy, setRefreshBusy] = useState(false);
  const [loaded, setLoaded] = useState(false);

  const atRef = useRef<HTMLInputElement>(null);
  const noteRef = useRef<HTMLTextAreaElement>(null);
  const exceptionRef = useRef<HTMLTextAreaElement>(null);
  const draftBaseVersion = useRef<number | null>(null);
  const draftLoaded = useRef(false);
  const dirty = useRef(false);
  const unsaved = useRef(false);
  useUnsavedWork(unsaved);

  const updateForm = (next: typeof form) => {
    dirty.current = true;
    setForm(next);
  };
  const updateFiles = (next: LocalFile[]) => {
    dirty.current = true;
    setFiles(next);
  };

  const load = async (isActive: () => boolean = () => true) => {
    setRefreshBusy(true);
    try {
      const cache = await db.tasks.get(id).catch(() => {
        if (isActive()) setError(t('error.storage'));
        return null;
      });
      if (!isActive()) return;
      if (cache?.owner === user.id) {
        setTask(cache.data);
        if (draftLoaded.current) {
          if (draftBaseVersion.current !== null && draftBaseVersion.current !== cache.data.version) {
            setVersionPrompt(
              `Task facts updated on the server (v${draftBaseVersion.current} → v${cache.data.version}). Review the current instructions before saving.`,
            );
          } else {
            if (draftBaseVersion.current === null) draftBaseVersion.current = cache.data.version;
            setVersionPrompt('');
          }
        }
      }
      try {
        const fetched = (await api('/tasks/' + id)).data;
        if (!isActive()) return;
        setTask(fetched);
        if (draftLoaded.current) {
          if (draftBaseVersion.current !== null && draftBaseVersion.current !== fetched.version) {
            setVersionPrompt(
              `Task facts updated on the server (v${draftBaseVersion.current} → v${fetched.version}). Review the current instructions before saving.`,
            );
          } else {
            if (draftBaseVersion.current === null) draftBaseVersion.current = fetched.version;
            setVersionPrompt('');
          }
        }
        await db.tasks.put({
          id,
          owner: user.id,
          data: fetched,
          refreshed_at: new Date().toISOString(),
        });
      } catch (e) {
        if (!isActive()) return;
        if (e instanceof ApiError && [403, 404].includes(e.status)) {
          setTask(null);
          await db.tasks.delete(id).catch(() => {});
        }
        if (isActive()) setError((e as Error).message);
      }
    } finally {
      if (isActive()) setRefreshBusy(false);
    }
  };

  useEffect(() => {
    let active = true;
    dirty.current = false;
    draftLoaded.current = false;
    draftBaseVersion.current = null;
    setLoaded(false);
    void load(() => active);
    readMeta('taskwork:' + user.id + ':' + id)
      .then((d) => {
        if (!active) return;
        if (d) {
          setForm(d.form);
          setFiles(d.files);
          if (typeof d.base_version === 'number') {
            draftBaseVersion.current = d.base_version;
          }
          if (d.reconciled_from) {
            setError(
              'Your earlier saved version is retained. Check the current task and these values before saving again.',
            );
          }
        }
        draftLoaded.current = true;
        setLoaded(true);
      })
      .catch(() => {
        if (!active) return;
        setError(t('error.storage'));
        draftLoaded.current = true;
        setLoaded(true);
      });
    return () => {
      active = false;
    };
  }, [id, user.id]);

  useEffect(() => {
    if (!loaded || task?.version === undefined) return;
    if (draftBaseVersion.current !== null && draftBaseVersion.current !== task.version) {
      setVersionPrompt(
        `Task facts updated on the server (v${draftBaseVersion.current} → v${task.version}). Review the current instructions before saving.`,
      );
    } else {
      if (draftBaseVersion.current === null) draftBaseVersion.current = task.version;
      setVersionPrompt('');
    }
  }, [loaded, task?.version]);

  useEffect(() => {
    if (!loaded || !dirty.current) return;
    let active = true;
    unsaved.current = true;
    const timer = setTimeout(
      () =>
        putMeta('taskwork:' + user.id + ':' + id, {
          form,
          files,
          ...(draftBaseVersion.current !== null ? {base_version: draftBaseVersion.current} : {}),
        })
          .then(() => {
            if (active) unsaved.current = false;
          })
          .catch(() =>
            setError('Could not save this task draft. Keep this view open and remove an optional photo.'),
          ),
      350,
    );
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [form, files, loaded, user.id, id]);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setError('');
    setFieldErrors({});
    const nextErrors: {at?: string; note?: string; exception?: string} = {};
    if (!form.at || Number.isNaN(new Date(form.at).getTime())) {
      nextErrors.at = 'Check the entered date and time.';
    }
    if (!form.note.trim()) {
      nextErrors.note = 'Enter an observation or action note.';
    }
    if (task.kind === 'mitigation' && !files.length && !form.exception.trim()) {
      nextErrors.exception = 'Provide action proof or explain an exception for independent review.';
    }
    if (nextErrors.at || nextErrors.note || nextErrors.exception) {
      setFieldErrors(nextErrors);
      setError(nextErrors.at || nextErrors.note || nextErrors.exception || 'Check the highlighted fields.');
      focusInvalid(nextErrors.at ? atRef.current : nextErrors.note ? noteRef.current : exceptionRef.current);
      return;
    }

    setBusy(true);
    try {
      if (
        files.length > 3 ||
        files.some((f) => f.blob.size > 5242880 || !['image/jpeg', 'image/png'].includes(f.mime))
      ) {
        throw new Error('Use up to three JPEG/PNG images, each at most 5 MB.');
      }
      const payload = {
        expected_version: task.version,
        note: form.note,
        ...(task.kind === 'inspection'
          ? {finding: form.finding, visited_at: toIso(form.at)}
          : {action_type: task.action_type, occurred_at: toIso(form.at)}),
      };
      const wantsClosure =
        task.kind === 'mitigation' ||
        ['not_observed_during_visit', 'referred', 'wrong_location'].includes(form.finding);
      const closure = wantsClosure
        ? {
            outcome: task.kind === 'mitigation' ? 'action_recorded' : form.finding,
            note: form.note,
            exception_reason: form.exception || null,
          }
        : null;
      await queueResult(user, task, payload, files, closure);
      dirty.current = false;
      unsaved.current = false;
      onSaved();
      go('/app/sync');
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  if (!loaded) return <p>Recovering saved task edits…</p>;
  if (!task) {
    return (
      <>
        <Heading title="Task unavailable" sub="Open a permitted task online once before using its cached facts." />
        {error && <Notice error>{error}</Notice>}
      </>
    );
  }

  const actionable = mayRecordTask(user, task) && (task.allowed_actions ? task.allowed_actions.includes(task.kind === 'inspection' ? 'inspections' : 'actions') : ['assigned', 'rework', 'in_progress'].includes(task.status));
  return (
    <div className="field-content">
      <Link to="/app/tasks" className="back">
        <ArrowLeft size={16} aria-hidden="true" />
        My tasks
      </Link>
      <Heading
        title={task.kind === 'inspection' ? 'Record inspection' : 'Record approved action'}
        sub={task.landmark_text || 'Location uncertainty: use the assigned instructions.'}
      />
      {error && <Notice error>{error}</Notice>}
      {versionPrompt && (
        <Notice error>
          {versionPrompt}{' '}
          <button
            type="button"
            onClick={() => {
              draftBaseVersion.current = task.version;
              setVersionPrompt('');
            }}
          >
            Acknowledge updated task
          </button>
        </Notice>
      )}
      <section className="panel task-facts">
        <div className="row-between">
          <Tag value={task.status} label={taskStatusLabel(task.kind, task.status)} />
          <span>
            Task v{task.version} · case v{task.case_version}
          </span>
        </div>
        <p>{task.instructions}</p>
        <p>
          <Clock size={15} aria-hidden="true" /> Due {time(task.due_at)}
        </p>
        {task.action_type && (
          <p>
            Approved action: <b>{text(task.action_type)}</b>
          </p>
        )}
        <button type="button" className="button" disabled={refreshBusy} onClick={() => void load()}>
          <RefreshCw size={16} aria-hidden="true" />
          {refreshBusy ? 'Refreshing…' : 'Refresh current task facts'}
        </button>
      </section>

      <form className="panel task-form" onSubmit={submit} noValidate>
        {task.kind === 'inspection' && (
          <label>
            Visit finding
            <select
              value={form.finding}
              onChange={(e) => updateForm({...form, finding: e.target.value})}
            >
              {[
                'visible_dust_observed',
                'not_observed_during_visit',
                'unable_to_access',
                'wrong_location',
                'referred',
              ].map((f) => (
                <option key={f} value={f}>
                  {text(f)}
                </option>
              ))}
            </select>
          </label>
        )}

        <div className="field-group">
          <div className="field-head">
            <label htmlFor="task-time">
              {task.kind === 'inspection' ? 'Visit time' : 'Action time'}
            </label>
            <span className="required" aria-hidden="true">{t('report.required')}</span>
          </div>
          <input
            id="task-time"
            ref={atRef}
            type="datetime-local"
            value={form.at}
            required
            aria-invalid={Boolean(fieldErrors.at) || undefined}
            aria-describedby={fieldErrors.at ? 'task-time-error' : undefined}
            onChange={(e) => {
              if (fieldErrors.at) setFieldErrors((prev) => ({...prev, at: undefined}));
              updateForm({...form, at: e.target.value});
            }}
          />
          <FieldError id="task-time-error" message={fieldErrors.at} />
        </div>

        <div className="field-group">
          <div className="field-head">
            <label htmlFor="task-note">Observation / action note</label>
            <span className="required" aria-hidden="true">{t('report.required')}</span>
          </div>
          <textarea
            id="task-note"
            ref={noteRef}
            value={form.note}
            required
            minLength={1}
            maxLength={2000}
            rows={4}
            aria-invalid={Boolean(fieldErrors.note) || undefined}
            aria-describedby={fieldErrors.note ? 'task-note-error' : undefined}
            onChange={(e) => {
              if (fieldErrors.note) setFieldErrors((prev) => ({...prev, note: undefined}));
              updateForm({...form, note: e.target.value});
            }}
          />
          <FieldError id="task-note-error" message={fieldErrors.note} />
        </div>

        <Photos files={files} onChange={updateFiles} />

        <label>
          Evidence photos{' '}
          <span className="optional">
            JPEG/PNG, max 3 × 5 MB{task.kind === 'mitigation' ? ' · photo or exception required' : ''}
          </span>
          <input
            type="file"
            accept="image/jpeg,image/png"
            multiple
            onChange={(e) => {
              try {
                const next = [...files, ...toFiles(e.target.files)];
                validatePhotos(next);
                updateFiles(next);
                setError('');
                if (fieldErrors.exception) setFieldErrors((prev) => ({...prev, exception: undefined}));
              } catch (err) {
                setError((err as Error).message);
              }
              e.target.value = '';
            }}
          />
        </label>

        {task.kind === 'mitigation' && (
          <div className="field-group">
            <div className="field-head">
              <label htmlFor="task-exception">Evidence exception reason</label>
              <span className="required" aria-hidden="true">{t('report.conditionalProof')}</span>
            </div>
            <textarea
              id="task-exception"
              ref={exceptionRef}
              rows={2}
              value={form.exception}
              aria-invalid={Boolean(fieldErrors.exception) || undefined}
              aria-describedby={fieldErrors.exception ? 'task-exception-error' : undefined}
              onChange={(e) => {
                if (fieldErrors.exception) setFieldErrors((prev) => ({...prev, exception: undefined}));
                updateForm({...form, exception: e.target.value});
              }}
            />
            <FieldError id="task-exception-error" message={fieldErrors.exception} />
          </div>
        )}

        <Notice>
          Saving here creates pending local intent. Only accepted server results are submitted; a
          separate reviewer decides closure.
          {task.kind === 'inspection' && ' Not observed during a visit does not invalidate an earlier event.'}
        </Notice>
        {!actionable && (
          <p className="small">This task is already submitted or accepted and cannot be overwritten locally.</p>
        )}
        <button type="submit" className="button primary" disabled={busy || !actionable || Boolean(versionPrompt)}>
          {busy ? 'Saving locally…' : 'Save result on this device'}
        </button>
      </form>
    </div>
  );
}

function Queue({user, onSiteChange}: {user: User; onSiteChange?: (name: string) => void}) {
  const reviewerMemberships = sitesFor(user, 'case.review');
  const [site, setSite] = useState(reviewerMemberships[0].site_id);
  const [status, setStatus] = useState('');
  const [from, setFrom] = useState('');
  const [to, setTo] = useState('');
  const [items, setItems] = useState<any[]>([]);
  const [next, setNext] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [refreshed, setRefreshed] = useState('');
  const sequence = useRef(0);
  const priorityTime=useRef('');
  const priorityEnabled=Boolean(reviewerMemberships.find(m=>m.site_id===site)?.features?.priority_rules);

  const load = async (cursor?: string) => {
    const request = ++sequence.current;
    if (!cursor) {
      priorityTime.current = '';
      setItems([]);
      setNext(null);
    }
    setBusy(true);
    setError('');
    try {
      const p = new URLSearchParams({
        site_id: site,
        ...(status ? {status} : {}),
        ...(from ? {received_from: from} : {}),
        ...(to ? {received_to: to} : {}),
        ...(cursor ? {cursor} : {}),
        ...(cursor&&priorityEnabled&&priorityTime.current?{as_of:priorityTime.current}:{}),
      });
      const r = await api(priorityEnabled ? '/sites/'+site+'/priority-queue?'+p.toString().replace('site_id='+site+'&','').replace('site_id='+site,'') : '/cases?' + p);
      if (request !== sequence.current) return;
      if (r.as_of) priorityTime.current = r.as_of;
      const activeSite = reviewerMemberships.find((m) => m.site_id === site);
      if (activeSite && onSiteChange) onSiteChange(activeSite.site_name);
      setItems((previous) =>
        cursor ? [...new Map([...previous, ...r.data].map((c) => [c.id, c])).values()] : r.data,
      );
      setNext(r.next_cursor);
      setRefreshed(new Date().toISOString());
    } catch (e) {
      if (request === sequence.current) setError((e as Error).message);
    } finally {
      if (request === sequence.current) setBusy(false);
    }
  };

  useEffect(() => {
    void load();
    return () => {
      sequence.current += 1;
    };
  }, [site, status, from, to,priorityEnabled]);

  return (
    <>
      <Heading
        title="Needs-review queue"
        sub="Check the observation, assign an owner, and preserve the action trail."
      >
        <button type="button" className="button" disabled={busy} onClick={() => void load()}>
          <RefreshCw size={16} aria-hidden="true" />
          {busy ? 'Refreshing…' : 'Refresh'}
        </button>
      </Heading>
      <div className="queue-tools">
        {reviewerMemberships.length > 1 && (
          <label>
            Site
            <select value={site} onChange={(e) => setSite(e.target.value)}>
              {reviewerMemberships.map((m) => (
                <option key={m.site_id} value={m.site_id}>
                  {m.site_name}
                </option>
              ))}
            </select>
          </label>
        )}
        <label>
          Case state
          <select value={status} onChange={(e) => setStatus(e.target.value)}>
            <option value="">All states</option>
            {[
              'received',
              'under_review',
              'assigned',
              'inspected',
              'mitigation_pending',
              'closure_review',
              'closed',
              'unsupported',
            ].map((s) => (
              <option key={s} value={s}>
                {text(s)}
              </option>
            ))}
          </select>
        </label>
        <label>
          Received from
          <input type="date" value={from} onChange={(e) => setFrom(e.target.value)} />
        </label>
        <label>
          Received to
          <input type="date" value={to} onChange={(e) => setTo(e.target.value)} />
        </label>
      </div>
      {error && <Notice error>{error}</Notice>}
      <div className="queue-note">
        <span>{priorityEnabled?'Inspection rule band, overdue work, received time / ID; unknown inputs remain needs review':'Needs review first, then received time / ID'}</span>
        <span role="status">{busy ? 'Updating queue…' : refreshed ? 'Updated ' + time(refreshed) : 'Waiting for server'}</span>
      </div>
      {busy && !items.length ? (
        <p>Loading your authorized site queue…</p>
      ) : !items.length ? (
        <Empty
          title="No reports match these filters"
          text="This says nothing about pollution. Adjust filters or wait for a received observation."
        />
      ) : (
        <div className="queue-list" aria-label="Cases in this view" aria-busy={busy}>
          <div className="queue-header">
            <span>Observation / evidence</span>
            <span>Time received</span>
            <span>State / next action</span>
            <span>Owner / due</span>
          </div>
          {items.map((c) => (
            <Link to={'/console/cases/' + c.id} key={c.id} className="queue-row">
              <div>
                <strong>{c.landmark_text || 'Approximate location; review needed'}</strong>
                <small>
                  {c.id.slice(0, 8)} · {c.category_label||text(c.category)}
                  {c.priority&&<span className="small"> · {c.priority.override_band||c.priority.band} · {c.priority.score??`${c.priority.lower}–${c.priority.upper}`} · {c.priority.rule_version}</span>}
                </small>
                <div className="tags">
                  {!c.media.length ? (
                    <span className="tag">No photo supplied</span>
                  ) : (
                    c.media.map((m: any) => <Tag key={m.id} value={m.state} />)
                  )}
                </div>
              </div>
              <div>
                <p>{time(c.received_at)}</p>
                <small>Observed {time(c.observed_at)}</small>
              </div>
              <div>
                <Tag value={c.status} />
                <small>Open evidence and permitted next action</small>
              </div>
              <div>
                {c.tasks.length ? (
                  <>
                    <small>{c.tasks.at(-1).assignee_name || c.tasks.at(-1).assignee_id.slice(0, 8)}</small>
                    <p>{time(c.tasks.at(-1).due_at)}</p>
                  </>
                ) : (
                  <span className="unassigned">Not assigned</span>
                )}
              </div>
            </Link>
          ))}
        </div>
      )}
      {next && (
        <button type="button" className="button" disabled={busy} onClick={() => void load(next)}>
          Load next cases
        </button>
      )}
    </>
  );
}

function RemoteImage({id}: {id: string}) {
  const [url, setUrl] = useState('');
  const [original, setOriginal] = useState('');
  const [originalBusy, setOriginalBusy] = useState(false);
  const [error, setError] = useState('');
  const activeId=useRef(id);
  const originalAbortRef=useRef<AbortController|null>(null);

  useEffect(() => {
    let active=true;activeId.current=id;
    originalAbortRef.current?.abort();
    originalAbortRef.current=null;
    setUrl('');setOriginal('');setOriginalBusy(false);setError('');
    api('/media/' + id + '/download')
      .then((r) => {
        if (!active) return;
        if (!validMediaBytesURL(id, r.data?.url)) {
          setError('Invalid private photo URL.');
          return;
        }
        setUrl(r.data.url);
      })
      .catch((e) => {if(active)setError(e.message)});
    return ()=>{
      active=false;activeId.current='';
      originalAbortRef.current?.abort();
      originalAbortRef.current=null;
    };
  }, [id]);
  useEffect(()=>()=>{if(original.startsWith('blob:'))URL.revokeObjectURL(original)},[original]);

  return (
    <div>
      {error && <Notice>{error}</Notice>}
      {url ? (
        <>
          <a href={url} target="_blank" rel="noopener noreferrer">
            <img loading="lazy" className="evidence-image" src={url} alt="Accepted evidence derivative; open full size" />
          </a>
          {original ? (
            <a className="button" href={original} download={'shield-original-'+id}>
              Download original photo
            </a>
          ) : (
            <button
              type="button"
              className="button"
              disabled={originalBusy}
              onClick={() => {
                originalAbortRef.current?.abort();
                const controller=new AbortController();
                originalAbortRef.current=controller;
                setOriginalBusy(true);
                setError('');
                originalPhotoURL(id, controller.signal)
                  .then((value) => {
                    if(activeId.current===id && !controller.signal.aborted)setOriginal(value);
                    else if(value.startsWith('blob:'))URL.revokeObjectURL(value);
                  })
                  .catch((e) => {
                    if(activeId.current===id && !controller.signal.aborted)setError(e.message);
                  })
                  .finally(() => {
                    if(originalAbortRef.current===controller)setOriginalBusy(false);
                  });
              }}
            >
              {originalBusy ? 'Loading original photo…' : 'Get original photo'}
            </button>
          )}
        </>
      ) : (
        !error && <p>Loading permitted photo…</p>
      )}
    </div>
  );
}

function CaseDetail({user, id}: {user: User; id: string}) {
  const [c, setC] = useState<any>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  async function load(signal?:AbortSignal) {
    setError('');
    try {
      const result=await api('/cases/' + id,{signal});
      if(!signal?.aborted)setC(result.data);
    } catch (e) {
      if(!signal?.aborted)setError((e as Error).message);
    }
  }

  useEffect(() => {
    const controller=new AbortController();setC(null);
    void load(controller.signal);
    return ()=>controller.abort();
  }, [id]);

  async function act(route: string, data: any) {
    setBusy(true);
    setError('');
    try {
      await post('/cases/' + id + '/' + route, {...data, expected_version: c.version});
      await load();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  if (!c) {
    return (
      <>
        <Heading title="Case detail" />
        {error ? <Notice error>{error} <button className="button" onClick={()=>void load()}>Retry loading case</button></Notice> : <p>Loading authorized evidence…</p>}
      </>
    );
  }

  const r = c.report;
  return (
    <>
      <Link to="/console/review" className="back">
        <ArrowLeft size={16} aria-hidden="true" />
        Review queue
      </Link>
      <Heading
        title={r.landmark_text || 'Location needs clarification'}
        sub={'Case ' + id.slice(0, 8) + ' · current version ' + c.version}
      >
        <Tag value={c.status} />
      </Heading>
      {error && (
        <Notice error>
          {error}{' '}
          <button type="button" onClick={() => void load()}>
            Refresh current facts
          </button>
        </Notice>
      )}
      <CaseJourney status={c.status} />
      <ReviewExtensions user={user} caseData={c} onChanged={()=>void load()}/>
      <div className="case-columns">
        <div>
          <section className="panel evidence-panel">
            <div className="panel-title">
              <h2>Source evidence</h2>
              <span>Human review first</span>
            </div>
            {r.media
              .filter((m: any) => m.purpose === 'source' && m.state === 'ready')
              .map((m: any) => (
                <RemoteImage key={m.id} id={m.id} />
              ))}
            {!r.media.some((m: any) => m.purpose === 'source') && (
              <div className="no-evidence">
                <Camera size={30} aria-hidden="true" />
                <p>No source photo supplied. Inspect the recorded facts.</p>
              </div>
            )}
            {r.media
              .filter((m: any) => m.purpose === 'source' && m.state !== 'ready')
              .map((m: any) => (
                <div className="media-line" key={m.id}>
                  <span>{text(m.purpose)}</span>
                  <Tag value={m.state} />
                </div>
              ))}
            <div className="facts">
              <Fact label="Observed" value={time(r.observed_at)} />
              <Fact label="Received" value={time(r.received_at)} />
              <Fact label="Location source" value={text(r.location_source)} />
              <Fact
                label="Reported coordinates"
                value={
                  r.location
                    ? `${r.location.latitude.toFixed(5)}, ${r.location.longitude.toFixed(5)}`
                    : 'Landmark only; uncertainty retained'
                }
              />
              <Fact label="Accuracy" value={r.accuracy_m ? `±${Math.round(r.accuracy_m)} m` : 'Unknown / landmark'} />
            </div>
            <p className="source-note">{r.description || 'No additional note.'}</p>
            <p className="small">
              Location/source/time are reported facts, not proof of presence. A photo is not a
              concentration measurement.
            </p>
          </section>

          <section className="panel timeline">
            <div className="panel-title">
              <h2>Recorded history</h2>
              <span>{c.events.length} events</span>
            </div>
            {c.events.map((e: any) => (
              <div className="timeline-row" key={e.version}>
                <span className="event-dot" />
                <div>
                  <strong>{text(e.event_type)}</strong>
                  <small>
                    {time(e.occurred_at)} · v{e.version}
                  </small>
                  {(e.payload.note || e.payload.reason) && <p>{e.payload.note || e.payload.reason}</p>}
                  {e.payload.exception_reason && (
                    <Notice>Evidence exception for review: {e.payload.exception_reason}</Notice>
                  )}
                </div>
              </div>
            ))}
          </section>
        </div>

        <div className="case-side">
          <section className="panel action-panel">
            <div className="panel-title">
              <h2>Next permitted action</h2>
              <LockKeyhole size={17} aria-hidden="true" />
            </div>
            {c.allowed_actions?.includes('review') && (
              <ReviewForm busy={busy} onSubmit={(d) => act('review', d)} />
            )}
            {c.allowed_actions?.includes('assign') && (
              <AssignmentForm configuration={c.configuration?.configuration} users={c.assignees} mitigation={false} busy={busy} onSubmit={(d) => act('assign', d)} />
            )}
            {c.allowed_actions?.includes('mitigation-tasks') && (
              <AssignmentForm
                users={c.assignees}
                configuration={c.configuration?.configuration}
                mitigation
                busy={busy}
                onSubmit={(d) => act('mitigation-tasks', d)}
              />
            )}
            {c.allowed_actions?.includes('closure-decision') && (
              <DecisionForm
                self={c.proof_actor_id === user.id}
                busy={busy}
                onSubmit={(d) => act('closure-decision', d)}
              />
            )}
            {c.status === 'closure_review' && c.proof_actor_id === user.id && <Notice>A different authorized reviewer must review your proof.</Notice>}
            {c.allowed_actions?.includes('reopen') && (
              <ReopenForm disposition={c.disposition} busy={busy} onSubmit={(reason) => act('reopen', {reason})} />
            )}
            {['assigned', 'mitigation_pending'].includes(c.status) && (
              <Notice>
                Waiting for the assigned actor’s result. Submission alone does not close this case.
              </Notice>
            )}
            {!navigator.onLine && (
              <p className="small offline-action-hint">
                You are offline. Reconnect to submit reviewer actions.
              </p>
            )}
            <p className="small">
              Final reviewer decisions require connectivity. Every mutation checks the current version
              and role.
            </p>
          </section>

          <section className="panel task-summary">
            <div className="panel-title">
              <h2>Assigned work</h2>
            </div>
            {!c.tasks.length && <p>No task assigned.</p>}
            {c.tasks.map((task: any) => (
              <div className="task-line" key={task.id}>
                <strong>{text(task.kind)}</strong>
                <Tag value={task.status} label={taskStatusLabel(task.kind, task.status)} />
                <p>{task.instructions}</p>
                <small>
                  Assignee {task.assignee_name || task.assignee_id.slice(0, 8)} · due {time(task.due_at)}
                </small>
              </div>
            ))}
          </section>

          <section className="panel result-summary">
            <div className="panel-title">
              <h2>Visit / action records</h2>
            </div>
            {c.results.map((v: any) => (
              <div key={v.id}>
                <h3>{text(v.payload.finding || v.payload.action_type)}</h3>
                <p>{v.payload.note}</p>
                <small>{time(v.payload.visited_at || v.payload.occurred_at)}</small>
                {v.payload.evidence_media_ids.map((mid: string) => (
                  <RemoteImage key={mid} id={mid} />
                ))}
              </div>
            ))}
            {!c.results.length && <p>No result recorded yet.</p>}
          </section>
        </div>
      </div>
    </>
  );
}

function ReviewForm({busy, onSubmit}: {busy: boolean; onSubmit: (v: any) => void}) {
  const [noteError, setNoteError] = useState('');
  const noteRef = useRef<HTMLTextAreaElement>(null);

  return (
    <form
      noValidate
      onSubmit={(e) => {
        e.preventDefault();
        const data = Object.fromEntries(new FormData(e.currentTarget));
        if (!String(data.note ?? '').trim()) {
          setNoteError('Enter a review note or location clarification.');
          focusInvalid(noteRef.current);
          return;
        }
        setNoteError('');
        onSubmit(data);
      }}
    >
      <h3>Review the observation</h3>
      <label>
        Decision
        <select name="decision">
          <option value="accept_for_inspection">Accept for inspection</option>
          <option value="unsupported">Unsupported (reason required)</option>
        </select>
      </label>
      <label>
        Visual relevance
        <select name="visual_relevance">
          <option value="relevant">Relevant</option>
          <option value="uncertain">Uncertain</option>
          <option value="not_relevant">Not relevant</option>
        </select>
      </label>
      <div className="field-group">
        <div className="field-head">
          <label htmlFor="review-note">Review note / location clarification</label>
          <span className="required" aria-hidden="true">{t('report.required')}</span>
        </div>
        <textarea
          id="review-note"
          ref={noteRef}
          name="note"
          required
          maxLength={2000}
          aria-invalid={Boolean(noteError) || undefined}
          aria-describedby={noteError ? 'review-note-error' : undefined}
          onChange={() => {
            if (noteError) setNoteError('');
          }}
        />
        <FieldError id="review-note-error" message={noteError} />
      </div>
      <button type="submit" className="button primary" disabled={busy || !navigator.onLine}>
        Save human review
      </button>
    </form>
  );
}

function AssignmentForm({
  configuration,
  users,
  mitigation,
  busy,
  onSubmit,
}: {
  configuration?:{action_types:{code:string;label:string}[];inspection_due_hours:number;mitigation_due_hours:number;response_contact:string};
  users: any[];
  mitigation: boolean;
  busy: boolean;
  onSubmit: (v: any) => void;
}) {
  const [errors, setErrors] = useState<{assignee?: string; due?: string; instructions?: string}>({});
  const assigneeRef = useRef<HTMLSelectElement>(null);
  const dueRef = useRef<HTMLInputElement>(null);
  const instructionsRef = useRef<HTMLTextAreaElement>(null);

  return (
    <form
      noValidate
      onSubmit={(e) => {
        e.preventDefault();
        const data = Object.fromEntries(new FormData(e.currentTarget));
        const nextErrors: {assignee?: string; due?: string; instructions?: string} = {};
        if (!String(data.assignee_id ?? '').trim()) nextErrors.assignee = 'Choose an authorized staff member.';
        if (!String(data.due_at ?? '').trim() || Number.isNaN(new Date(String(data.due_at)).getTime())) {
          nextErrors.due = 'Enter a valid due date and time.';
        }
        if (!String(data.instructions ?? '').trim()) {
          nextErrors.instructions = 'Enter clear instructions for the assigned actor.';
        }
        if (nextErrors.assignee || nextErrors.due || nextErrors.instructions) {
          setErrors(nextErrors);
          focusInvalid(
            nextErrors.assignee
              ? assigneeRef.current
              : nextErrors.due
                ? dueRef.current
                : instructionsRef.current,
          );
          return;
        }
        setErrors({});
        onSubmit({
          ...data,
          due_at: toIso(data.due_at as string),
          ...(!mitigation ? {task_kind: 'inspection'} : {}),
        });
      }}
    >
      <h3>{mitigation ? 'Assign approved mitigation' : 'Assign inspection'}</h3>
      <div className="field-group">
        <div className="field-head">
          <label htmlFor={mitigation ? 'mit-assignee' : 'insp-assignee'}>Named assignee</label>
          <span className="required" aria-hidden="true">{t('report.required')}</span>
        </div>
        <select
          id={mitigation ? 'mit-assignee' : 'insp-assignee'}
          ref={assigneeRef}
          name="assignee_id"
          required
          aria-invalid={Boolean(errors.assignee) || undefined}
          aria-describedby={errors.assignee ? 'assign-assignee-error' : undefined}
          onChange={() => {
            if (errors.assignee) setErrors((prev) => ({...prev, assignee: undefined}));
          }}
        >
          <option value="">Choose authorized staff</option>
          {users
            .filter((u) => mitigation || u.role === 'inspector')
            .map((u) => (
              <option key={u.id + u.role} value={u.id}>
                {u.display_name} · {u.role}
              </option>
            ))}
        </select>
        <FieldError id="assign-assignee-error" message={errors.assignee} />
      </div>
      {configuration?.response_contact && <p className="notice">Response instructions: {configuration.response_contact}</p>}
      {mitigation && (
        <label>
          Approved action
          <select name="action_type">
            {(configuration?.action_types||['road_cleaning_recorded','suppression_activity_recorded','monitoring_requested','referral_recorded'].map(code=>({code,label:text(code)}))).map(a=><option key={a.code} value={a.code}>{a.label}</option>)}
          </select>
        </label>
      )}
      <div className="field-group">
        <div className="field-head">
          <label htmlFor={mitigation ? 'mit-due' : 'insp-due'}>Due time</label>
          <span className="required" aria-hidden="true">{t('report.required')}</span>
        </div>
        <input
          id={mitigation ? 'mit-due' : 'insp-due'}
          ref={dueRef}
          name="due_at"
          defaultValue={localDate(new Date(Date.now()+(configuration?(mitigation?configuration.mitigation_due_hours:configuration.inspection_due_hours):24)*3600000).toISOString())}
          type="datetime-local"
          required
          aria-invalid={Boolean(errors.due) || undefined}
          aria-describedby={errors.due ? 'assign-due-error' : undefined}
          onChange={() => {
            if (errors.due) setErrors((prev) => ({...prev, due: undefined}));
          }}
        />
        <FieldError id="assign-due-error" message={errors.due} />
      </div>
      <div className="field-group">
        <div className="field-head">
          <label htmlFor={mitigation ? 'mit-instructions' : 'insp-instructions'}>Instructions</label>
          <span className="required" aria-hidden="true">{t('report.required')}</span>
        </div>
        <textarea
          id={mitigation ? 'mit-instructions' : 'insp-instructions'}
          ref={instructionsRef}
          name="instructions"
          required
          maxLength={2000}
          aria-invalid={Boolean(errors.instructions) || undefined}
          aria-describedby={errors.instructions ? 'assign-instructions-error' : undefined}
          onChange={() => {
            if (errors.instructions) setErrors((prev) => ({...prev, instructions: undefined}));
          }}
        />
        <FieldError id="assign-instructions-error" message={errors.instructions} />
      </div>
      <button type="submit" className="button primary" disabled={busy || !navigator.onLine}>
        {mitigation ? 'Create mitigation task' : 'Assign inspector'}
      </button>
    </form>
  );
}

function DecisionForm({self, busy, onSubmit}: {self: boolean; busy: boolean; onSubmit: (v: any) => void}) {
  const [reasonError, setReasonError] = useState('');
  const reasonRef = useRef<HTMLTextAreaElement>(null);

  return (
    <form
      noValidate
      onSubmit={(e) => {
        e.preventDefault();
        const data = Object.fromEntries(new FormData(e.currentTarget));
        if (!String(data.reason ?? '').trim()) {
          setReasonError('Enter a reason for the closure or rework decision.');
          focusInvalid(reasonRef.current);
          return;
        }
        setReasonError('');
        onSubmit(data);
      }}
    >
      <h3>Independent closure review</h3>
      {self && <Notice error>You submitted this proof. A different authorized reviewer must decide.</Notice>}
      <label>
        Decision
        <select name="decision">
          <option value="approve">Approve reviewed disposition</option>
          <option value="request_rework">Request rework</option>
        </select>
      </label>
      <div className="field-group">
        <div className="field-head">
          <label htmlFor="closure-reason">Reason</label>
          <span className="required" aria-hidden="true">{t('report.required')}</span>
        </div>
        <textarea
          id="closure-reason"
          ref={reasonRef}
          name="reason"
          required
          maxLength={2000}
          aria-invalid={Boolean(reasonError) || undefined}
          aria-describedby={reasonError ? 'closure-reason-error' : undefined}
          onChange={() => {
            if (reasonError) setReasonError('');
          }}
        />
        <FieldError id="closure-reason-error" message={reasonError} />
      </div>
      <button type="submit" className="button primary" disabled={self || busy || !navigator.onLine}>
        Record closure decision
      </button>
    </form>
  );
}

function ReopenForm({
  disposition,
  busy,
  onSubmit,
}: {
  disposition: string;
  busy: boolean;
  onSubmit: (reason: string) => void;
}) {
  const [reasonError, setReasonError] = useState('');
  const reasonRef = useRef<HTMLTextAreaElement>(null);

  return (
    <form
      noValidate
      onSubmit={(e) => {
        e.preventDefault();
        const reason = String(new FormData(e.currentTarget).get('reason') ?? '').trim();
        if (!reason) {
          setReasonError('Enter a reason to reopen this case.');
          focusInvalid(reasonRef.current);
          return;
        }
        setReasonError('');
        onSubmit(reason);
      }}
    >
      <p>Disposition: {disposition}</p>
      <div className="field-group">
        <div className="field-head">
          <label htmlFor="reopen-reason">Reason to reopen</label>
          <span className="required" aria-hidden="true">{t('report.required')}</span>
        </div>
        <textarea
          id="reopen-reason"
          ref={reasonRef}
          name="reason"
          required
          maxLength={2000}
          aria-invalid={Boolean(reasonError) || undefined}
          aria-describedby={reasonError ? 'reopen-reason-error' : undefined}
          onChange={() => {
            if (reasonError) setReasonError('');
          }}
        />
        <FieldError id="reopen-reason-error" message={reasonError} />
      </div>
      <button type="submit" className="button" disabled={busy || !navigator.onLine}>
        Reopen for review
      </button>
    </form>
  );
}

class RootErrorBoundary extends React.Component<{children: React.ReactNode}, {hasError: boolean}> {
  constructor(props: {children: React.ReactNode}) {
    super(props);
    this.state = {hasError: false};
  }
  static getDerivedStateFromError() {
    return {hasError: true};
  }
  componentDidCatch(error: unknown) {
    console.error('SHIELD UI error:', error);
  }
  render() {
    if (this.state.hasError) {
      return (
        <main className="reading">
          <h1>Something went wrong</h1>
          <p>Your saved local observations remain on this device. Reload the page to continue.</p>
          <button type="button" className="button" onClick={() => location.reload()}>
            Reload SHIELD
          </button>
        </main>
      );
    }
    return this.props.children;
  }
}

window.addEventListener('unhandledrejection', (event) => {
  console.error('Unhandled async error:', event.reason);
});

createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <RootErrorBoundary>
      <App />
    </RootErrorBoundary>
  </React.StrictMode>,
);
