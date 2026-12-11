import {test, expect, type Page} from '@playwright/test';

const SITE_ID = 'site-1';
const USER_INSPECTOR = {
  id: 'user-inspector',
  identifier: 'inspector@shield.demo',
  display_name: 'Inspector Demo',
  csrf_token: 'csrf-token',
  default_route: '/app/tasks',
  memberships: [
    {
      site_id: SITE_ID,
      site_name: 'North Yard',
      role: 'contractor',
      capabilities: ['field.sync', 'task.assigned', 'report.create'],
    },
  ],
};

const TASK_1 = {
  id: 'task-1',
  site_id: SITE_ID,
  primary_report_id: 'rep-1',
  kind: 'inspection',
  status: 'assigned',
  version: 1,
  case_version: 1,
  due_at: new Date(Date.now() + 86400000).toISOString(),
  landmark_text: 'Gate 3 stockyard',
  instructions: 'Inspect downwind perimeter.',
  allowed_actions: ['inspections'],
};

async function setupMockApp(page: Page, onRequest?: (url: string) => void) {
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

  await page.route('**/api/v1/**', async (route) => {
    const url = new URL(route.request().url());
    const p = url.pathname.replace(/^\/api\/v1/, '');
    onRequest?.(url.pathname + url.search);

    if (p === '/public/config') {
      return route.fulfill({json: {data: {public_landing: false}}});
    }
    if (p === '/auth/config') {
      return route.fulfill({json: {data: {mode: 'local'}}});
    }
    if (p === '/session/status') {
      return route.fulfill({json: {data: {authenticated: true}}});
    }
    if (p === '/session') {
      return route.fulfill({json: {data: USER_INSPECTOR}});
    }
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
    if (p === '/tasks' && url.searchParams.get('mine') === 'true') {
      return route.fulfill({json: {data: [TASK_1]}});
    }
    if (p === '/tasks/task-1') {
      return route.fulfill({json: {data: TASK_1}});
    }
    if (p === '/reports') {
      return route.fulfill({json: {data: [], next_cursor: null}});
    }
    return route.fulfill({status: 404, json: {detail: 'Unhandled mock route: ' + p}});
  });
}

async function readStoreRecords(page: Page, store: 'meta' | 'drafts') {
  return page.evaluate(
    (storeName) =>
      new Promise<any[]>((resolve, reject) => {
        const req = indexedDB.open('shield-field-v1');
        req.onerror = () => reject(req.error);
        req.onsuccess = () => {
          const db = req.result;
          const tx = db.transaction(storeName, 'readonly');
          const all = tx.objectStore(storeName).getAll();
          all.onsuccess = () => resolve(all.result);
          all.onerror = () => reject(all.error);
        };
      }),
    store,
  );
}

test('Tasks does not re-run prepare() on tick events and runs it on explicit Refresh', async ({page}) => {
  let prepareCalls = 0;
  await setupMockApp(page, (pathAndQuery) => {
    if (/\/api\/v1\/(bootstrap|tasks\?mine=true)/.test(pathAndQuery)) {
      prepareCalls += 1;
    }
  });

  await page.goto('/app/tasks');
  await expect(page.getByRole('heading', {name: 'My tasks', exact: true})).toBeVisible();
  await expect(page.getByText('Gate 3 stockyard')).toBeVisible();

  const initialCalls = prepareCalls;
  expect(initialCalls).toBeGreaterThan(0);

  // Trigger syncEvents -> tick increments multiple times via BroadcastChannel and offline/online events
  await page.evaluate(() => {
    const ch = new BroadcastChannel('shield-field-changes');
    ch.postMessage('changed');
    ch.postMessage('changed');
    ch.close();
    window.dispatchEvent(new Event('offline'));
  });
  await page.waitForTimeout(300);
  expect(prepareCalls).toBe(initialCalls);

  // Explicit Refresh button still runs prepare()
  await page.getByRole('button', {name: 'Refresh', exact: true}).click();
  await expect.poll(() => prepareCalls).toBeGreaterThan(initialCalls);
});

test('Viewing a task does not autosave a phantom taskwork draft until user edits', async ({page}) => {
  await setupMockApp(page);
  await page.goto('/app/tasks/task-1');
  await expect(page.getByRole('heading', {name: 'Record inspection', exact: true})).toBeVisible();

  // Wait past the 350ms autosave debounce without touching any input
  await page.waitForTimeout(600);
  const metaBeforeEdit = await readStoreRecords(page, 'meta');
  expect(metaBeforeEdit.some((m) => String(m.key).startsWith('taskwork:'))).toBe(false);

  // Editing a field triggers the autosave
  await page.getByLabel(/Observation \/ action note/).fill('Observed dust near conveyor.');
  await expect
    .poll(async () => {
      const metaAfterEdit = await readStoreRecords(page, 'meta');
      return metaAfterEdit.some((m) => String(m.key).startsWith('taskwork:'));
    })
    .toBe(true);
});

test('Late GPS fix after Capture unmount does not write an orphaned draft', async ({page}) => {
  await setupMockApp(page);
  await page.addInitScript(() => {
    (window as any).__gpsCallbackFired = false;
    Object.defineProperty(navigator, 'geolocation', {
      configurable: true,
      value: {
        getCurrentPosition(success: (pos: any) => void) {
          setTimeout(() => {
            (window as any).__gpsCallbackFired = true;
            success({coords: {longitude: 77.2, latitude: 28.6, accuracy: 15}});
          }, 250);
        },
      },
    });
  });

  await page.goto('/app/report');
  await page.getByRole('button', {name: 'No photo / unsafe to capture'}).click();
  await page.getByRole('button', {name: 'Use GPS', exact: true}).click();

  // Navigate away before the delayed geolocation callback resolves
  await page.getByRole('link', {name: 'My reports', exact: true}).click();
  await expect(page.getByRole('heading', {name: 'My reports', exact: true})).toBeVisible();

  await page.waitForFunction(() => (window as any).__gpsCallbackFired === true);
  await page.waitForTimeout(150);

  const drafts = await readStoreRecords(page, 'drafts');
  expect(drafts.some((d) => Boolean(d.location))).toBe(false);
});
