import {test, expect, type Page} from '@playwright/test';

const SITE_ID = 'b2222222-2222-4222-8222-222222222222';
const ACTOR_ID = 'a1111111-1111-4111-8111-111111111111';
const OTHER_USER_ID = 'e5555555-5555-4555-8555-555555555555';
const TASK_ID = 'f6666666-6666-4666-8666-666666666666';
const CASE_ID = 'c7777777-7777-4777-8777-777777777777';
const REPORT_ID = 'd8888888-8888-4888-8888-888888888888';
const MEDIA_ID = '11111111-2222-4333-8444-555555555555';

const MULTI_ROLE_USER = {
  id: ACTOR_ID,
  identifier: 'multi@shield.demo',
  display_name: 'Multi Role Demo',
  csrf_token: 'csrf-token',
  default_route: '/app/tasks',
  memberships: [
    {
      site_id: SITE_ID,
      site_name: 'North Yard',
      role: 'inspector',
      capabilities: ['field.sync', 'report.create', 'report.own', 'task.assigned', 'inspection.record'],
    },
    {
      site_id: SITE_ID,
      site_name: 'North Yard',
      role: 'reviewer',
      capabilities: ['field.sync', 'report.create', 'report.own', 'case.review', 'case.assign', 'case.close'],
      features: {observation_map: true},
    },
    {
      site_id: SITE_ID,
      site_name: 'North Yard',
      role: 'tenant_admin',
      capabilities: ['access.manage', 'settings.read', 'settings.write', 'settings.approve'],
    },
  ],
};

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

test('Closure deadlock recovery (409 refresh + 422 dismiss) and refreshOwn > 100 reports', async ({page}) => {
  await installMockServiceWorker(page);
  let inspectionCalls = 0;
  let closureCalls = 0;
  let serverCaseVersion = 2;
  let serverTaskStatus = 'assigned';
  let serverCaseStatus = 'assigned';

  // Generate 120 reports across 6 pages (20 per page) to prove refreshOwn has no 5-page cap.
  const totalReports = 120;
  const allReports = Array.from({length: totalReports}, (_, i) => ({
    id: `00000000-0000-4000-8000-${String(i + 1).padStart(12, '0')}`,
    client_report_id: `10000000-0000-4000-8000-${String(i + 1).padStart(12, '0')}`,
    case_id: `20000000-0000-4000-8000-${String(i + 1).padStart(12, '0')}`,
    site_id: SITE_ID,
    category: 'dust_event',
    landmark_text: `Landmark ${i + 1}`,
    observed_at: new Date().toISOString(),
    received_at: new Date().toISOString(),
    description: 'desc',
    case_status: 'received',
    media: [],
    timeline: [],
  }));

  await page.route('**/api/v1/**', async (route) => {
    const url = new URL(route.request().url());
    const p = url.pathname.replace(/^\/api\/v1/, '');
    const method = route.request().method();
    if (p === '/public/config') return route.fulfill({json: {data: {public_landing: false}}});
    if (p === '/auth/config') return route.fulfill({json: {data: {mode: 'local'}}});
    if (p === '/session/status') return route.fulfill({json: {data: {authenticated: true}}});
    if (p === '/session') return route.fulfill({json: {data: MULTI_ROLE_USER}});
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
    if (p === '/tasks' && method === 'GET') {
      return route.fulfill({
        json: {
          data: [
            {
              id: TASK_ID,
              site_id: SITE_ID,
              case_id: CASE_ID,
              primary_report_id: REPORT_ID,
              assignee_id: ACTOR_ID,
              kind: 'inspection',
              status: serverTaskStatus,
              version: 1,
              case_version: serverCaseVersion,
              case_status: serverCaseStatus,
              due_at: new Date(Date.now() + 3600000).toISOString(),
              instructions: 'Inspect gate',
              landmark_text: 'North Gate',
              media: [],
            },
          ],
        },
      });
    }
    if (p === `/tasks/${TASK_ID}` && method === 'GET') {
      return route.fulfill({
        json: {
          data: {
            id: TASK_ID,
            site_id: SITE_ID,
            case_id: CASE_ID,
            primary_report_id: REPORT_ID,
            assignee_id: ACTOR_ID,
            kind: 'inspection',
            status: serverTaskStatus,
            version: serverTaskStatus === 'submitted' ? 2 : 1,
            case_version: serverCaseVersion,
            case_status: serverCaseStatus,
            due_at: new Date(Date.now() + 3600000).toISOString(),
            instructions: 'Inspect gate',
            landmark_text: 'North Gate',
            media: [],
            allowed_actions: serverTaskStatus === 'assigned' ? ['inspections'] : [],
          },
        },
      });
    }
    if (p === `/tasks/${TASK_ID}/inspections` && method === 'POST') {
      inspectionCalls += 1;
      serverTaskStatus = 'submitted';
      serverCaseStatus = 'inspected';
      serverCaseVersion = 3;
      return route.fulfill({
        status: 201,
        json: {data: {case_id: CASE_ID, case_version: 3, status: 'inspected', record_id: 'res-1', task_version: 2}},
      });
    }
    if (p === `/cases/${CASE_ID}/closure-requests` && method === 'POST') {
      closureCalls += 1;
      const body = route.request().postDataJSON();
      // First call fails with 409 because another reviewer bumped case_version to 5 on the server.
      if (closureCalls === 1) {
        serverCaseVersion = 5;
        return route.fulfill({
          status: 409,
          contentType: 'application/problem+json',
          body: JSON.stringify({detail: 'A newer case version exists.'}),
        });
      }
      // Second call must receive refreshed expected_version === 5.
      if (body.expected_version !== 5) {
        return route.fulfill({status: 409, json: {detail: 'Still stale version ' + body.expected_version}});
      }
      serverCaseStatus = 'closure_review';
      serverCaseVersion = 6;
      return route.fulfill({json: {data: {case_id: CASE_ID, case_version: 6, status: 'closure_review'}}});
    }
    if (p === '/reports' && method === 'GET') {
      const offset = Number(url.searchParams.get('cursor') || '0');
      const slice = allReports.slice(offset, offset + 20);
      const next = offset + 20 < allReports.length ? String(offset + 20) : null;
      return route.fulfill({json: {data: slice, next_cursor: next}});
    }
    return route.fulfill({status: 404, json: {detail: 'Unhandled ' + p}});
  });

  await page.goto(`/app/tasks/${TASK_ID}`);
  await expect(page.getByRole('heading', {name: 'Record inspection'})).toBeVisible();
  await page.getByLabel('Visit finding').selectOption('not_observed_during_visit');
  await page.getByLabel('Observation / action note').fill('No visible dust at visit time.');
  await page.getByRole('button', {name: 'Save result on this device'}).click();
  await expect(page).toHaveURL('/app/sync');

  // Sync once: inspection succeeds (op.result saved), closure-requests returns 409 -> blocked.
  await page.getByRole('button', {name: 'Sync now', exact: true}).click();
  await expect(page.getByText('Needs attention', {exact: true})).toBeVisible();
  await expect(page.getByText(/Result recorded; review request pending/)).toBeVisible();
  expect(inspectionCalls).toBe(1);
  expect(closureCalls).toBe(1);

  // Recovery button refreshes case_version from /tasks/:id and retries closure without re-sending inspection.
  await page.getByRole('button', {name: 'Refresh case & retry review request', exact: true}).click();
  await expect(page.getByText('No queued operations', {exact: true})).toBeVisible();
  expect(inspectionCalls).toBe(1);
  expect(closureCalls).toBe(2);

  // All 120 reports across 6 pages were synced down into drafts (no 5-page cap).
  await expect.poll(async () => (await readStore(page, 'drafts')).length).toBe(120);

  // Now verify 422 dismissal path: seed a blocked op with saved result and dismiss it.
  await page.evaluate(
    async ({actorId, taskId, caseId, reportId}) => {
      const db = await new Promise<IDBDatabase>((resolve) => {
        const r = indexedDB.open('shield-field-v1');
        r.onsuccess = () => resolve(r.result);
      });
      await new Promise<void>((resolve) => {
        const tx = db.transaction('outbox', 'readwrite');
        tx.objectStore('outbox').put({
          id: 'blocked-422-op',
          owner: actorId,
          kind: 'result',
          aggregate: taskId + ':9',
          payload: {expected_version: 9, action_type: 'road_cleaning_recorded', occurred_at: new Date().toISOString(), note: 'Done'},
          files: [],
          state: 'blocked',
          attempts: 1,
          next_at: 0,
          created_at: new Date().toISOString(),
          last_status: 422,
          error: 'Result recorded; review request pending. Missing proof.',
          task_id: taskId,
          report_id: reportId,
          result: {case_id: caseId, case_version: 5},
          closure: {outcome: 'action_recorded', note: 'Done', exception_reason: null},
          closure_id: crypto.randomUUID(),
        });
        tx.oncomplete = () => {
          db.close();
          resolve();
        };
      });
    },
    {actorId: ACTOR_ID, taskId: TASK_ID, caseId: CASE_ID, reportId: REPORT_ID},
  );
  await page.goto('/app/sync');
  await expect(page.getByRole('button', {name: 'Dismiss pending review request', exact: true})).toBeVisible();
  await page.getByRole('button', {name: 'Dismiss pending review request', exact: true}).click();
  await expect(page.getByText('No queued operations', {exact: true})).toBeVisible();
});

test('Persistent Idempotency-Key across retries on export-grants, invitation change, and config publish', async ({page}) => {
  await installMockServiceWorker(page);
  const keys = {exportGrant: [] as string[], inviteAction: [] as string[], configPublish: [] as string[]};

  await page.route('**/api/v1/**', async (route) => {
    const url = new URL(route.request().url());
    const p = url.pathname.replace(/^\/api\/v1/, '');
    const method = route.request().method();
    const key = route.request().headers()['idempotency-key'] || '';
    if (p === '/public/config') return route.fulfill({json: {data: {public_landing: false}}});
    if (p === '/auth/config') return route.fulfill({json: {data: {mode: 'local'}}});
    if (p === '/session/status') return route.fulfill({json: {data: {authenticated: true}}});
    if (p === '/session') return route.fulfill({json: {data: MULTI_ROLE_USER}});
    if (p === '/access' || p === '/access/policy') {
      return route.fulfill({
        json: {
          data: {
            site: {id: SITE_ID, name: 'North Yard'},
            users: [
              {
                id: OTHER_USER_ID,
                display_name: 'Reviewer Two',
                identifier: 'r2@shield.demo',
                active: true,
                export_grant: {active: false, version: 0},
                memberships: [{role: 'reviewer', active: true, version: 1}],
              },
            ],
            history: [],
            roles: [{role: 'reviewer', label: 'Reviewer', capabilities: ['case.review']}],
          },
          next_cursor: null,
        },
      });
    }
    if (p === '/access/invitations' && method === 'GET') {
      return route.fulfill({
        json: {
          data: [
            {
              id: 'inv-1',
              email: 'invitee@shield.demo',
              display_name: 'Invitee',
              role: 'reporter',
              status: 'failed',
              version: 1,
              reason: 'Initial',
              expires_at: new Date(Date.now() + 86400000).toISOString(),
            },
          ],
          next_cursor: null,
        },
      });
    }
    if (p === '/access/export-grants' && method === 'POST') {
      keys.exportGrant.push(key);
      if (keys.exportGrant.length === 1) return route.abort('failed');
      return route.fulfill({json: {data: {version: 1, active: true}}});
    }
    if (p === '/access/invitations/inv-1/revoke' && method === 'POST') {
      keys.inviteAction.push(key);
      if (keys.inviteAction.length === 1) return route.abort('failed');
      return route.fulfill({json: {data: {id: 'inv-1', status: 'revoked', version: 2}}});
    }
    if (p === `/sites/${SITE_ID}/configuration` && method === 'GET') {
      return route.fulfill({
        json: {
          data: {
            version: 1,
            configuration: {
              categories: [{code: 'dust_event', label: 'Dust event'}],
              action_types: [{code: 'road_cleaning_recorded', label: 'Road cleaning'}],
              inspection_due_hours: 24,
              mitigation_due_hours: 48,
              response_contact: '',
              features: {},
            },
            proposals: [
              {
                version: 2,
                base_version: 1,
                reason: 'Test proposal',
                configuration: {
                  categories: [{code: 'dust_event', label: 'Dust event'}],
                  action_types: [{code: 'road_cleaning_recorded', label: 'Road cleaning'}],
                  inspection_due_hours: 24,
                  mitigation_due_hours: 48,
                  response_contact: '',
                  features: {},
                },
              },
            ],
            publications: [],
          },
        },
      });
    }
    if (p === `/sites/${SITE_ID}/configuration/2/publish` && method === 'POST') {
      keys.configPublish.push(key);
      if (keys.configPublish.length === 1) return route.abort('failed');
      return route.fulfill({json: {data: {version: 2, status: 'published', prior_version: 1}}});
    }
    return route.fulfill({status: 404, json: {detail: 'Unhandled ' + p}});
  });

  await page.goto('/console/access');
  await page.getByRole('button', {name: 'Manage access for Reviewer Two', exact: true}).click();
  await page.getByLabel('Export grant reason', {exact: true}).fill('Approved export');
  await page.getByRole('button', {name: 'Grant export access', exact: true}).click();
  await expect(page.getByRole('alert')).toBeVisible();
  await page.getByRole('button', {name: 'Grant export access', exact: true}).click();
  await expect(page.getByRole('status').filter({hasText: 'Separate export permission recorded'})).toBeVisible();
  expect(keys.exportGrant).toHaveLength(2);
  expect(keys.exportGrant[0]).toBe(keys.exportGrant[1]);

  await page.getByLabel('Reason for invitation action', {exact: true}).fill('No longer needed');
  await page.getByRole('button', {name: 'Revoke invitation', exact: true}).click();
  await expect(page.getByRole('alert')).toBeVisible();
  await page.getByRole('button', {name: 'Revoke invitation', exact: true}).click();
  await expect(page.getByRole('status').filter({hasText: 'Invitation revoked'})).toBeVisible();
  expect(keys.inviteAction).toHaveLength(2);
  expect(keys.inviteAction[0]).toBe(keys.inviteAction[1]);

  await page.goto('/console/settings');
  await page.getByLabel('Publication approval reason', {exact: true}).fill('Publish v2');
  await page.getByRole('button', {name: 'Publish revision 2', exact: true}).click();
  await expect(page.getByRole('alert')).toBeVisible();
  await page.getByRole('button', {name: 'Publish revision 2', exact: true}).click();
  await expect(page.getByRole('status').filter({hasText: 'Configuration revision 2 published'})).toBeVisible();
  expect(keys.configPublish).toHaveLength(2);
  expect(keys.configPublish[0]).toBe(keys.configPublish[1]);
});

test('SPA links avoid full document reloads and originalPhotoURL revokes blob URLs on unmount', async ({page}) => {
  await installMockServiceWorker(page);
  await page.route('**/api/v1/**', async (route) => {
    const url = new URL(route.request().url());
    const p = url.pathname.replace(/^\/api\/v1/, '');
    if (p === '/public/config') return route.fulfill({json: {data: {public_landing: true}}});
    if (p === '/auth/config') return route.fulfill({json: {data: {mode: 'local'}}});
    if (p === '/session/status') return route.fulfill({json: {data: {authenticated: true}}});
    if (p === '/session') return route.fulfill({json: {data: MULTI_ROLE_USER}});
    if (p === `/sites/${SITE_ID}/map`) {
      return route.fulfill({
        json: {
          data: {
            as_of: new Date().toISOString(),
            location_notice: 'Rounded',
            points: [
              {
                id: CASE_ID,
                status: 'received',
                observed_at: new Date().toISOString(),
                landmark_text: 'Map Point 1',
                longitude: 85.1,
                latitude: 21.1,
                uncertainty_m: 1600,
              },
            ],
          },
        },
      });
    }
    if (p === `/cases/${CASE_ID}`) {
      return route.fulfill({
        json: {
          data: {
            id: CASE_ID,
            site_id: SITE_ID,
            status: 'received',
            version: 1,
            allowed_actions: [],
            events: [],
            tasks: [],
            results: [],
            assignees: [],
            report: {
              id: REPORT_ID,
              site_id: SITE_ID,
              category: 'dust_event',
              landmark_text: 'Map Point 1',
              observed_at: new Date().toISOString(),
              received_at: new Date().toISOString(),
              description: '',
              case_id: CASE_ID,
              case_status: 'received',
              media: [{id: MEDIA_ID, purpose: 'source', state: 'ready'}],
              timeline: [],
            },
          },
        },
      });
    }
    if (p === `/media/${MEDIA_ID}/download`) {
      const isOriginal = url.searchParams.get('variant') === 'original';
      return route.fulfill({
        json: {
          data: {
            url: `/api/v1/media/${MEDIA_ID}/bytes?expires=9999999999&kind=${isOriginal ? 'original' : 'download'}&signature=ok`,
            size_bytes: 16,
            download_chunk_bytes: isOriginal ? 8 : 100,
            mime: 'image/png',
          },
        },
      });
    }
    if (p === `/media/${MEDIA_ID}/bytes`) {
      const isOriginal = url.searchParams.get('kind') === 'original';
      if (isOriginal) {
        return route.fulfill({status: 206, body: Buffer.from('12345678'), headers: {'Content-Type': 'image/png'}});
      }
      return route.fulfill({status: 200, body: Buffer.from('jpegbytes'), headers: {'Content-Type': 'image/jpeg'}});
    }
    if (p === '/cases') return route.fulfill({json: {data: [], next_cursor: null}});
    return route.fulfill({status: 404, json: {detail: 'Unhandled ' + p}});
  });

  // 1. PublicExplanation SPA links
  await page.goto('/about');
  await expect(page.getByRole('heading', {name: 'Who uses it'})).toBeVisible();
  await page.evaluate(() => {
    (window as any).__spaMarker = 'kept';
  });
  await page.locator('main').getByRole('link', {name: 'Help', exact: true}).click();
  await expect(page).toHaveURL('/help');
  expect(await page.evaluate(() => (window as any).__spaMarker)).toBe('kept');

  // 2. ObservationMap SVG & list SPA links + blob URL revocation on unmount
  await page.goto('/console/map');
  await expect(page.locator('svg.observation-map a')).toHaveCount(1);
  await page.evaluate(() => {
    (window as any).__spaMarker = 'kept-map';
    (window as any).__revokedBlobs = [] as string[];
    const origRevoke = URL.revokeObjectURL.bind(URL);
    URL.revokeObjectURL = (u: string) => {
      (window as any).__revokedBlobs.push(u);
      return origRevoke(u);
    };
  });
  await page.locator('svg.observation-map a').first().click();
  await expect(page).toHaveURL(`/console/cases/${CASE_ID}`);
  expect(await page.evaluate(() => (window as any).__spaMarker)).toBe('kept-map');

  await page.getByRole('button', {name: 'Get original photo', exact: true}).click();
  const downloadLink = page.getByRole('link', {name: 'Download original photo', exact: true});
  await expect(downloadLink).toBeVisible();
  const blobUrl = await downloadLink.getAttribute('href');
  expect(blobUrl).toMatch(/^blob:/);

  // Navigate back via SPA Link -> RemoteImage unmounts and revokes blobUrl.
  await page.locator('#main').getByRole('link', {name: 'Review queue', exact: true}).click();
  await expect(page).toHaveURL('/console/review');
  const revoked = await page.evaluate(() => (window as any).__revokedBlobs as string[]);
  expect(revoked).toContain(blobUrl);
});
