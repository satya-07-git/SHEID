import {test, expect, type Page} from '@playwright/test';

const BASE = process.env.SHIELD_TEST_URL || 'http://127.0.0.1:4180';
const SITE_ID = 'b2222222-2222-4222-8222-222222222222';
const ACTOR_ID = 'a1111111-1111-4111-8111-111111111111';
const AUTH_USER_ID = 'c3333333-3333-4333-8333-333333333333';
const SESSION_ID = 'd4444444-4444-4444-8444-444444444444';

const USER = {
  id: ACTOR_ID,
  identifier: 'reporter@shield.demo',
  display_name: 'Field Reporter',
  csrf_token: 'csrf-token',
  default_route: '/app/report',
  memberships: [
    {
      site_id: SITE_ID,
      site_name: 'North Yard',
      role: 'reporter',
      capabilities: ['field.sync', 'report.create'],
    },
  ],
};

const encode = (value: unknown) => Buffer.from(JSON.stringify(value)).toString('base64url');
const accessToken = () =>
  encode({alg: 'HS256', typ: 'JWT'}) +
  '.' +
  encode({
    sub: AUTH_USER_ID,
    session_id: SESSION_ID,
    aud: 'authenticated',
    iss: BASE + '/_provider/auth/v1',
    iat: Math.floor(Date.now() / 1000),
    exp: Math.floor(Date.now() / 1000) + 3600,
  }) +
  '.fixture';

async function installMockServiceWorker(page: Page) {
  await page.addInitScript(() => {
    const controller = {
      postMessage(_msg: unknown, transfer?: MessagePort[]) {
        transfer?.[0]?.postMessage({ready: true});
      },
    };
    Object.defineProperty(navigator, 'serviceWorker', {
      configurable: true,
      value: {
        controller,
        register: async () => ({}),
        addEventListener: () => {},
        removeEventListener: () => {},
      },
    });
  });
}

async function readStore(page: Page, store: 'outbox' | 'meta' | 'drafts') {
  return page.evaluate(
    (name) =>
      new Promise<any[]>((resolve, reject) => {
        const req = indexedDB.open('shield-field-v1');
        req.onerror = () => reject(req.error);
        req.onsuccess = () => {
          const db = req.result;
          const tx = db.transaction(name, 'readonly');
          const all = tx.objectStore(name).getAll();
          all.onsuccess = () => {
            db.close();
            resolve(all.result);
          };
          all.onerror = () => {
            db.close();
            reject(all.error);
          };
        };
      }),
    store,
  );
}

async function setupLocalReporter(page: Page) {
  await installMockServiceWorker(page);
  await page.route('**/api/v1/**', async (route) => {
    const url = new URL(route.request().url());
    const p = url.pathname.replace(/^\/api\/v1/, '');
    if (p === '/public/config') return route.fulfill({json: {data: {public_landing: false}}});
    if (p === '/auth/config') return route.fulfill({json: {data: {mode: 'local'}}});
    if (p === '/session/status') return route.fulfill({json: {data: {authenticated: true}}});
    if (p === '/session') return route.fulfill({json: {data: USER}});
    if (p === '/session/logout') return route.fulfill({json: {data: {signed_out: true}}});
    if (p === '/bootstrap') {
      return route.fulfill({
        json: {
          data: {
            site_id: SITE_ID,
            config_revision: 1,
            expires_at: new Date(Date.now() + 86400000).toISOString(),
            configuration: {categories: [{code: 'dust_event', label: 'Dust event'}]},
          },
        },
      });
    }
    if (p === '/reports' && route.request().method() === 'GET') {
      return route.fulfill({json: {data: [], next_cursor: null}});
    }
    if (p.startsWith('/reports/') && route.request().method() === 'GET') {
      const id = p.slice('/reports/'.length);
      return route.fulfill({
        json: {
          data: {
            id,
            case_id: 'case-1',
            case_status: 'received',
            media: [],
            timeline: [],
          },
        },
      });
    }
    return route.fulfill({status: 404, json: {detail: 'Unhandled mock route: ' + p}});
  });
  await page.goto('/app/report');
  await page.getByRole('button', {name: 'Prepare for field', exact: true}).click();
  await expect(page.locator('.field-checklist').getByText('Prepared', {exact: true})).toBeVisible();
}

async function queueOfflineReport(page: Page, landmark = 'SYNTHETIC Junction ' + Date.now()) {
  await page.getByRole('button', {name: 'No photo / unsafe to capture'}).click();
  await page.getByLabel(/Landmark/).fill(landmark);
  await page.getByRole('button', {name: 'Save report on this device'}).click();
  await expect(page).toHaveURL(/\/app\/reports\//);
}

test('Unbounded retry guard: transient 500 stops at 10 attempts, moves to blocked in Sync, and manual Sync recovers', async ({
  page,
  context,
}) => {
  await setupLocalReporter(page);
  await context.setOffline(true);
  await queueOfflineReport(page);

  let postCount = 0;
  let shouldFail = true;
  await page.route('**/api/v1/reports', async (route) => {
    if (route.request().method() !== 'POST') return route.continue();
    postCount += 1;
    if (shouldFail) {
      return route.fulfill({
        status: 500,
        contentType: 'application/problem+json',
        body: JSON.stringify({detail: 'Synthetic server bug'}),
      });
    }
    const payload = route.request().postDataJSON();
    return route.fulfill({
      status: 201,
      json: {
        data: {
          report_id: 'rep-1',
          case_id: 'case-1',
          received_at: new Date().toISOString(),
          client_report_id: payload.client_report_id,
        },
      },
    });
  });

  // Seed 9 prior failed attempts so the next attempt crosses the 10-attempt ceiling cleanly.
  await page.evaluate(async () => {
    const db = await new Promise<IDBDatabase>((resolve) => {
      const r = indexedDB.open('shield-field-v1');
      r.onsuccess = () => resolve(r.result);
    });
    await new Promise<void>((resolve) => {
      const tx = db.transaction('outbox', 'readwrite');
      const store = tx.objectStore('outbox');
      const req = store.getAll();
      req.onsuccess = () => {
        const op = req.result[0];
        store.put({...op, attempts: 9, first_failed_at: Date.now() - 60000, next_at: 0});
      };
      tx.oncomplete = () => {
        db.close();
        resolve();
      };
    });
  });

  await context.setOffline(false);
  await expect.poll(async () => (await readStore(page, 'outbox'))[0]?.state).toBe('blocked');
  const blockedOp = (await readStore(page, 'outbox'))[0];
  expect(blockedOp.attempts).toBe(10);
  expect(blockedOp.last_status).toBe(500);
  expect(blockedOp.error).toContain('Needs attention: automatic sync stopped after 10 failed attempts.');
  expect(blockedOp.error).toContain('Synthetic server bug');

  const countWhenBlocked = postCount;
  await page.evaluate(() => dispatchEvent(new Event('online')));
  await page.waitForTimeout(250);
  expect(postCount).toBe(countWhenBlocked);

  await page.getByRole('link', {name: /Sync/}).click();
  await expect(page).toHaveURL('/app/sync');
  await expect(page.getByText('Needs attention', {exact: true})).toBeVisible();
  await expect(page.getByText(/automatic sync stopped after 10 failed attempts/i)).toBeVisible();

  shouldFail = false;
  await page.getByRole('button', {name: 'Sync now', exact: true}).click();
  await expect(page.getByText('No queued operations', {exact: true})).toBeVisible();
  expect((await readStore(page, 'outbox')).length).toBe(0);
});

test('Permanent client statuses (400, 404) move immediately to blocked on first failure', async ({page, context}) => {
  for (const status of [400, 404]) {
    await setupLocalReporter(page);
    await context.setOffline(true);
    await queueOfflineReport(page, `SYNTHETIC ${status} ${Date.now()}`);
    let attempts = 0;
    await page.route('**/api/v1/reports', async (route) => {
      if (route.request().method() !== 'POST') return route.continue();
      attempts += 1;
      return route.fulfill({
        status,
        contentType: 'application/problem+json',
        body: JSON.stringify({detail: `Permanent status ${status}`}),
      });
    });

    await context.setOffline(false);
    await expect.poll(async () => (await readStore(page, 'outbox'))[0]?.state).toBe('blocked');
    const op = (await readStore(page, 'outbox'))[0];
    expect(op.attempts).toBe(1);
    expect(op.last_status).toBe(status);
    expect(op.error).toBe(`Permanent status ${status}`);
    expect(attempts).toBe(1);

    // Clear outbox before the next status iteration.
    await page.evaluate(async () => {
      const db = await new Promise<IDBDatabase>((resolve) => {
        const r = indexedDB.open('shield-field-v1');
        r.onsuccess = () => resolve(r.result);
      });
      await new Promise<void>((resolve) => {
        const tx = db.transaction(['outbox', 'drafts'], 'readwrite');
        tx.objectStore('outbox').clear();
        tx.objectStore('drafts').clear();
        tx.oncomplete = () => {
          db.close();
          resolve();
        };
      });
    });
    await page.unroute('**/api/v1/reports');
  }
});

test('Non-ApiError faults (TypeError / QuotaExceededError) move to blocked with raw message instead of re-queueing', async ({
  page,
  context,
}) => {
  await setupLocalReporter(page);
  await context.setOffline(true);
  await queueOfflineReport(page);

  await page.route('**/api/v1/reports', async (route) => {
    if (route.request().method() !== 'POST') return route.continue();
    const payload = route.request().postDataJSON();
    return route.fulfill({
      status: 201,
      json: {
        data: {
          report_id: 'rep-quota',
          case_id: 'case-quota',
          received_at: new Date().toISOString(),
          client_report_id: payload.client_report_id,
        },
      },
    });
  });

  // Inject a QuotaExceededError on drafts.put during sync receipt persistence.
  await page.evaluate(() => {
    const original = IDBObjectStore.prototype.put;
    (window as any).restorePut = () => {
      IDBObjectStore.prototype.put = original;
    };
    IDBObjectStore.prototype.put = function (...args: any[]) {
      if (this.name === 'drafts') {
        throw new DOMException('Local IndexedDB quota exhausted', 'QuotaExceededError');
      }
      return original.apply(this, args as any);
    };
  });

  await context.setOffline(false);
  await expect.poll(async () => (await readStore(page, 'outbox'))[0]?.state).toBe('blocked');
  const blocked = (await readStore(page, 'outbox'))[0];
  expect(blocked.last_status).toBeUndefined();
  expect(blocked.error).toContain('Local IndexedDB quota exhausted');

  await page.getByRole('link', {name: /Sync/}).click();
  await expect(page).toHaveURL('/app/sync');
  await expect(page.getByText('Needs attention', {exact: true})).toBeVisible();
  await expect(page.getByText('Local IndexedDB quota exhausted')).toBeVisible();

  await page.evaluate(() => (window as any).restorePut());
});

test('Malformed op.result throws TypeError -> blocked with raw message, and 24h retry timeout moves 503 to blocked', async ({
  page,
  context,
}) => {
  await setupLocalReporter(page);
  await page.route('**/api/v1/reports', async (route) => {
    if (route.request().method() !== 'POST') return route.continue();
    return route.fulfill({status: 503, json: {detail: 'Upstream temporarily down'}});
  });

  // Seed one malformed result op and one 25-hour-old failing report op directly in outbox.
  await page.evaluate(async (owner) => {
    const db = await new Promise<IDBDatabase>((resolve) => {
      const r = indexedDB.open('shield-field-v1');
      r.onsuccess = () => resolve(r.result);
    });
    await new Promise<void>((resolve) => {
      const tx = db.transaction('outbox', 'readwrite');
      const store = tx.objectStore('outbox');
      store.put({
        id: 'op-malformed-result',
        owner,
        aggregate: 'task-1:1',
        kind: 'result',
        task_id: 'task-1',
        report_id: 'rep-1',
        payload: {finding: 'visible_dust_observed'},
        files: [],
        result: {unexpected: true},
        closure: {outcome: 'visible_dust_observed', note: 'Close'},
        closure_id: 'closure-1',
        state: 'queued',
        attempts: 0,
        next_at: 0,
        created_at: new Date().toISOString(),
      });
      store.put({
        id: 'op-aged-503',
        owner,
        aggregate: 'rep-aged',
        kind: 'report',
        payload: {client_report_id: 'rep-aged'},
        files: [],
        state: 'queued',
        attempts: 1,
        first_failed_at: Date.now() - 25 * 3600000,
        next_at: 0,
        created_at: new Date(Date.now() - 25 * 3600000).toISOString(),
      });
      tx.oncomplete = () => {
        db.close();
        resolve();
      };
    });
  }, ACTOR_ID);

  // Also seed the draft for op-aged-503 so it reaches the POST /reports call.
  await page.evaluate(async (owner) => {
    const db = await new Promise<IDBDatabase>((resolve) => {
      const r = indexedDB.open('shield-field-v1');
      r.onsuccess = () => resolve(r.result);
    });
    await new Promise<void>((resolve) => {
      const tx = db.transaction('drafts', 'readwrite');
      tx.objectStore('drafts').put({
        id: 'rep-aged',
        owner,
        site_id: 'b2222222-2222-4222-8222-222222222222',
        category: 'dust_event',
        observed_at: new Date().toISOString(),
        landmark_text: 'Aged draft',
        description: '',
        files: [],
        state: 'queued',
        created_at: new Date(Date.now() - 25 * 3600000).toISOString(),
      });
      tx.oncomplete = () => {
        db.close();
        resolve();
      };
    });
  }, ACTOR_ID);

  await context.setOffline(false);
  await page.getByRole('link', {name: /Sync/}).click();
  await page.getByRole('button', {name: 'Sync now', exact: true}).click();

  await expect.poll(async () => {
    const ops = await readStore(page, 'outbox');
    return ops.length === 2 && ops.every((o) => o.state === 'blocked');
  }).toBe(true);

  const ops = await readStore(page, 'outbox');
  const malformed = ops.find((o) => o.id === 'op-malformed-result');
  const aged = ops.find((o) => o.id === 'op-aged-503');
  expect(malformed.last_status).toBeUndefined();
  expect(malformed.error).toContain('Saved task result is missing case metadata.');
  expect(aged.attempts).toBe(2);
  expect(aged.last_status).toBe(503);
  expect(aged.error).toContain('Needs attention: automatic sync timed out after 24 hours of failed retries.');
  await expect(page.getByText('Saved task result is missing case metadata.')).toBeVisible();
  await expect(page.getByText(/timed out after 24 hours of failed retries/)).toBeVisible();
});

test('Sign-out succeeds offline, on status 0, and on 5xx, clearing actor cache and staying signed out', async ({
  page,
  context,
}) => {
  await setupLocalReporter(page);

  // 1. Offline sign-out with empty outbox must succeed on a shared field device.
  await context.setOffline(true);
  await page.getByRole('button', {name: 'Sign out', exact: true}).click();
  await expect(page).toHaveURL('/login');
  await expect(page.getByRole('status').filter({hasText: 'Signed out on this device'})).toBeVisible();
  const actorAfterOfflineSignOut = (await readStore(page, 'meta')).find((m) => m.key === 'actor');
  expect(actorAfterOfflineSignOut).toBeUndefined();

  // Reconnecting with unauthenticated server session must keep user at /login (no cached actor).
  await context.setOffline(false);
  await page.route('**/api/v1/session/status', (route) => route.fulfill({json: {data: {authenticated: false}}}));
  await page.reload();
  await expect(page).toHaveURL('/login');
  await expect(page.getByRole('heading', {name: 'Sign in to SHIELD'})).toBeVisible();
  await page.unroute('**/api/v1/session/status');

  // 2. Online sign-out when /session/logout fails with status 0 (network drop) must clear actor cache and sign out.
  await page.goto('/app/report');
  await expect(page.locator('.field-checklist').getByText('Prepared', {exact: true})).toBeVisible();
  await page.route('**/api/v1/session/logout', (route) => route.abort());
  await page.getByRole('button', {name: 'Sign out', exact: true}).click();
  await expect(page).toHaveURL('/login');
  await expect(page.getByRole('status').filter({hasText: 'Signed out on this device'})).toBeVisible();
  expect((await readStore(page, 'meta')).find((m) => m.key === 'actor')).toBeUndefined();
  await page.unroute('**/api/v1/session/logout');

  // 3. Online sign-out when /session/logout fails with 503 must clear actor cache and sign out.
  await page.goto('/app/report');
  await expect(page.locator('.field-checklist').getByText('Prepared', {exact: true})).toBeVisible();
  await page.route('**/api/v1/session/logout', (route) =>
    route.fulfill({status: 503, json: {detail: 'Backend unavailable'}}),
  );
  await page.getByRole('button', {name: 'Sign out', exact: true}).click();
  await expect(page).toHaveURL('/login');
  await expect(page.getByRole('status').filter({hasText: 'Signed out on this device'})).toBeVisible();
  expect((await readStore(page, 'meta')).find((m) => m.key === 'actor')).toBeUndefined();
});

test('Supabase sign-out uses scope=global online and falls back to scope=local offline or on global failure', async ({
  page,
  context,
}) => {
  const logoutScopes: string[] = [];
  let failGlobal = false;

  await installMockServiceWorker(page);
  await page.route('**/api/v1/**', async (route) => {
    const url = new URL(route.request().url());
    const p = url.pathname.replace(/^\/api\/v1/, '');
    if (p === '/public/config') return route.fulfill({json: {data: {public_landing: false}}});
    if (p === '/auth/config') {
      return route.fulfill({
        json: {
          data: {
            mode: 'supabase',
            url: BASE + '/_provider',
            publishable_key: 'sb_publishable_fixture',
            google_enabled: true,
            email_enabled: true,
          },
        },
      });
    }
    if (p === '/session') return route.fulfill({json: {data: USER}});
    if (p === '/session/logout') return route.fulfill({json: {data: {signed_out: true}}});
    if (p === '/invitations/preview') return route.fulfill({status: 404, json: {detail: 'None'}});
    if (p === '/bootstrap') {
      return route.fulfill({
        json: {
          data: {
            site_id: SITE_ID,
            config_revision: 1,
            expires_at: new Date(Date.now() + 86400000).toISOString(),
            configuration: {categories: [{code: 'dust_event', label: 'Dust event'}]},
          },
        },
      });
    }
    if (p === '/reports') return route.fulfill({json: {data: [], next_cursor: null}});
    return route.fulfill({status: 404, json: {detail: 'Unhandled: ' + p}});
  });

  await page.route('**/_provider/auth/v1/**', async (route) => {
    const url = new URL(route.request().url());
    if (url.pathname.endsWith('/logout')) {
      const scope = url.searchParams.get('scope') || 'unset';
      logoutScopes.push(scope);
      if (failGlobal && scope === 'global') {
        return route.fulfill({status: 500, json: {error: 'server_error'}});
      }
      return route.fulfill({json: {}});
    }
    if (url.pathname.endsWith('/verify')) {
      return route.fulfill({
        json: {
          access_token: accessToken(),
          refresh_token: 'fixture-refresh-token',
          expires_in: 3600,
          token_type: 'bearer',
          user: {
            id: AUTH_USER_ID,
            aud: 'authenticated',
            email: 'reporter@shield.demo',
            email_confirmed_at: new Date().toISOString(),
          },
        },
      });
    }
    return route.fulfill({json: {}});
  });

  async function signInOtp() {
    await page.goto('/login');
    await page.getByLabel('Email address', {exact: true}).fill('reporter@shield.demo');
    await page.getByRole('button', {name: 'Send sign-in code', exact: true}).click();
    await page.getByLabel('Verification code', {exact: true}).fill('12345678');
    await page.getByRole('button', {name: 'Verify and sign in', exact: true}).click();
    await expect(page).toHaveURL('/app/report');
  }

  // 1. Online sign-out revokes globally (scope=global).
  await signInOtp();
  await page.getByRole('button', {name: 'Sign out', exact: true}).click();
  await expect(page).toHaveURL('/login');
  expect(logoutScopes).toEqual(['global']);
  const tokensOnline = await page.evaluate(() =>
    Object.keys(localStorage).filter((k) => k.includes('auth-token')),
  );
  expect(tokensOnline).toEqual([]);

  // 2. Online sign-out where scope=global fails with 500 falls back to scope=local and clears tokens.
  logoutScopes.length = 0;
  failGlobal = true;
  await signInOtp();
  await page.getByRole('button', {name: 'Sign out', exact: true}).click();
  await expect(page).toHaveURL('/login');
  expect(logoutScopes).toEqual(['global', 'local']);
  const tokensFallback = await page.evaluate(() =>
    Object.keys(localStorage).filter((k) => k.includes('auth-token')),
  );
  expect(tokensFallback).toEqual([]);

  // 3. Offline sign-out skips scope=global and clears local provider tokens + actor cache.
  logoutScopes.length = 0;
  failGlobal = false;
  await signInOtp();
  await context.setOffline(true);
  await page.getByRole('button', {name: 'Sign out', exact: true}).click();
  await expect(page).toHaveURL('/login');
  expect(logoutScopes.includes('global')).toBe(false);
  const tokensOffline = await page.evaluate(() =>
    Object.keys(localStorage).filter((k) => k.includes('auth-token')),
  );
  expect(tokensOffline).toEqual([]);
  const actorOffline = (await readStore(page, 'meta')).find((m) => m.key === 'actor');
  expect(actorOffline).toBeUndefined();
});
