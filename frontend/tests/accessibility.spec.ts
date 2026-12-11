import {test, expect, type Page} from '@playwright/test';
import AxeBuilder from '@axe-core/playwright';
import fs from 'node:fs';
import path from 'node:path';

const root = path.resolve(import.meta.dirname, '../..');

function readPassword(): string {
  const credsPath = path.join(root, '.runtime/demo-accounts.json');
  const creds = JSON.parse(fs.readFileSync(credsPath, 'utf8'));
  return creds.password;
}

async function login(page: Page, name: string) {
  const password = readPassword();
  await page.goto('/login');
  await page.getByLabel('Identifier', {exact: true}).fill(name + '@shield.demo');
  await page.getByLabel('Password', {exact: true}).fill(password);
  await page.getByRole('button', {name: 'Sign in', exact: true}).click();

  let settled = false;
  const alert = page.locator('main [role="alert"]').first();
  await Promise.race([
    page.waitForURL((url) => !url.pathname.endsWith('/login'), {timeout: 12000}).then(() => {
      settled = true;
    }),
    alert.waitFor({state: 'visible', timeout: 12000}).then(
      async () => {
        if (!settled) {
          throw new Error(`Sign-in failed for ${name}@shield.demo: ${await alert.textContent()}`);
        }
      },
      () => {},
    ),
  ]);
}

async function expectNoA11yViolations(page: Page, label: string) {
  const results = await new AxeBuilder({page}).analyze();
  expect(results.violations, `Accessibility violations on ${label}`).toEqual([]);
}

async function checkFieldReportRoute(page: Page, labelPrefix: string) {
  await page.goto('/app/report');
  await expect(page.getByRole('heading', {name: 'Report dust', exact: true})).toBeVisible();
  await expect(page.getByText('Recovering any saved local draft…')).toBeHidden();
  await expect(page.getByRole('button', {name: 'No photo / unsafe to capture', exact: true})).toBeVisible();
  await expectNoA11yViolations(page, `${labelPrefix} (/app/report step 1)`);

  await page.getByRole('button', {name: 'No photo / unsafe to capture', exact: true}).click();
  await expect(page.getByRole('button', {name: 'Save report on this device', exact: true})).toBeVisible();
  await expect(page.getByRole('combobox', {name: 'Category', exact: true})).toBeVisible();
  await expectNoA11yViolations(page, `${labelPrefix} (/app/report step 2)`);
}

test('public and auth routes have no automated axe accessibility violations', async ({page}) => {
  await page.goto('/login');
  await expect(page.locator('h1').first()).toBeVisible();
  await expect(page.getByText('Loading sign-in options…')).toBeHidden();
  await expect(page.getByRole('button', {name: /Sign in|Send sign-in code/}).first()).toBeVisible();
  await expectNoA11yViolations(page, '/login (desktop)');

  await page.setViewportSize({width: 360, height: 800});
  await expectNoA11yViolations(page, '/login (360px mobile)');
  await page.setViewportSize({width: 1280, height: 720});

  await page.goto('/help');
  await expect(page.getByRole('heading', {name: 'Help for safe field work', exact: true})).toBeVisible();
  await expectNoA11yViolations(page, '/help');

  await page.goto('/privacy');
  await expect(page.getByRole('heading', {name: 'Privacy & evidence boundaries', exact: true})).toBeVisible();
  await expectNoA11yViolations(page, '/privacy');

  await page.route('**/api/v1/public/config', (route) =>
    route.fulfill({json: {data: {public_landing: true}}}),
  );
  await page.goto('/about');
  await expect(page.getByRole('heading', {name: 'Who uses it', exact: true})).toBeVisible();
  await expectNoA11yViolations(page, '/about');
});

test('authenticated field shell has no automated axe accessibility violations', async ({browser}) => {
  const reporterCtx = await browser.newContext();
  try {
    const page = await reporterCtx.newPage();
    await login(page, 'reporter');

    await checkFieldReportRoute(page, 'reporter desktop');

    await page.setViewportSize({width: 360, height: 800});
    await checkFieldReportRoute(page, 'reporter 360px mobile');
    await page.setViewportSize({width: 1280, height: 720});

    await page.goto('/app/reports');
    await expect(page.getByRole('heading', {name: 'My reports', exact: true})).toBeVisible();
    await expect(page.getByRole('button', {name: 'Refresh', exact: true})).toBeVisible();
    await expect(page.locator('.record-list, :text("No reports yet")').first()).toBeVisible();
    await expectNoA11yViolations(page, '/app/reports');

    await page.goto('/app/sync');
    await expect(page.getByRole('heading', {name: 'Sync centre', exact: true})).toBeVisible();
    await expect(page.getByRole('button', {name: 'Sync now', exact: true})).toBeVisible();
    await expectNoA11yViolations(page, '/app/sync');

    await page.goto('/account/security');
    await expect(page.getByRole('heading', {name: 'Account security', exact: true})).toBeVisible();
    await expect(
      page.getByText(/Local synthetic demo accounts do not enroll|Current authentication level: aal/),
    ).toBeVisible();
    await expectNoA11yViolations(page, '/account/security');
  } finally {
    await reporterCtx.close();
  }

  const inspectorCtx = await browser.newContext();
  try {
    const page = await inspectorCtx.newPage();
    await login(page, 'inspector');

    await page.goto('/app/tasks');
    await expect(page.getByRole('heading', {name: 'My tasks', exact: true})).toBeVisible();
    await expect(page.getByRole('button', {name: 'Refresh', exact: true})).toBeVisible();
    await expect(page.locator('.task-group, :text("No assigned tasks")').first()).toBeVisible();
    await expectNoA11yViolations(page, '/app/tasks (desktop)');

    await page.setViewportSize({width: 360, height: 800});
    await expectNoA11yViolations(page, '/app/tasks (360px mobile)');
  } finally {
    await inspectorCtx.close();
  }
});

test('authenticated console shell has no automated axe accessibility violations', async ({browser}) => {
  const reviewerCtx = await browser.newContext();
  try {
    const page = await reviewerCtx.newPage();
    await login(page, 'reviewer');

    await page.goto('/console/review');
    await expect(page.getByRole('heading', {name: 'Needs-review queue', exact: true})).toBeVisible();
    await expect(page.getByText('Loading your authorized site queue…')).toBeHidden();
    await expect(page.getByText('Updating queue…')).toBeHidden();
    await expect(page.locator('.queue-list, :text("No reports match these filters")').first()).toBeVisible();
    await expectNoA11yViolations(page, '/console/review (desktop)');

    await page.setViewportSize({width: 360, height: 800});
    await expectNoA11yViolations(page, '/console/review (360px mobile)');
  } finally {
    await reviewerCtx.close();
  }

  const adminCtx = await browser.newContext();
  try {
    const page = await adminCtx.newPage();
    await login(page, 'admin');

    await page.goto('/console/access');
    await expect(page.getByRole('heading', {name: 'Site access', exact: true})).toBeVisible();
    await expect(page.getByText('Loading authorized access…')).toBeHidden();
    await expect(page.getByText('Loading invitations…')).toBeHidden();
    await expect(page.getByRole('heading', {name: 'Invited accounts', exact: true})).toBeVisible();
    await expect(page.getByRole('heading', {name: 'Invite a new user', exact: true})).toBeVisible();
    await expectNoA11yViolations(page, '/console/access');

    await page.goto('/console/settings');
    await expect(page.getByRole('heading', {name: 'Access policy & settings', exact: true})).toBeVisible();
    await expect(page.getByText('Loading authorized access…')).toBeHidden();
    await expect(page.getByText('Loading site configuration…')).toBeHidden();
    await expect(page.getByRole('heading', {name: 'Role permissions', exact: true})).toBeVisible();
    await expect(page.getByRole('heading', {name: 'Approved configuration', exact: true})).toBeVisible();
    await expectNoA11yViolations(page, '/console/settings (desktop)');

    await page.setViewportSize({width: 360, height: 800});
    await expectNoA11yViolations(page, '/console/settings (360px mobile)');
  } finally {
    await adminCtx.close();
  }
});
