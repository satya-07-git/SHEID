import {test, expect, type Page} from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';
const root = path.resolve(import.meta.dirname, '../..');
const credentials = JSON.parse(fs.readFileSync(path.join(root, '.runtime/demo-accounts.json'), 'utf8'));
async function login(page: Page, name: string) {
  await page.goto('/login');
  await page.getByLabel('Identifier', {exact: true}).fill(name + '@shield.demo');
  await page.getByLabel('Password', {exact: true}).fill(credentials.password);
  await page.getByRole('button', {name: 'Sign in', exact: true}).click();
  await expect(page).not.toHaveURL(/\/login$/);
}

test('admin workspace manages an explicit grant and revocation with an audited reason', async ({page, browser}) => {
  await login(page, 'admin');
  await expect(page).toHaveURL('/console/access');
  await expect(page.getByRole('heading', {name: 'Site access', exact: true})).toBeVisible();
  await expect(page.getByRole('link', {name: 'Review queue', exact: true})).toHaveCount(0);
  const account = page.getByRole('article').filter({has: page.getByRole('heading', {name: 'Reporter2 · demo', exact: true})});
  await account.getByRole('button', {name: /Manage access/}).click();
  await page.getByRole('combobox', {name: 'Role', exact: true}).selectOption('reviewer');
  await page.getByLabel('Reason for access change').fill('Synthetic browser reviewer grant');
  await page.getByRole('button', {name: 'Record access change'}).click();
  await expect(page.getByRole('status').filter({hasText: 'Reviewer access granted'})).toBeVisible();
  await expect(page.getByText('Synthetic browser reviewer grant', {exact: true})).toBeVisible();
  const other = await browser.newContext();
  const reporter = await other.newPage();
  try {
    await login(reporter, 'reporter2');
    await expect(reporter).toHaveURL('/console/review');
    await expect(reporter.getByRole('link', {name: 'Open field workspace'})).toBeVisible();
    await account.getByRole('button', {name: /Manage access/}).click();
    await page.getByRole('combobox', {name: 'Role', exact: true}).selectOption('reviewer');
    await expect(page.getByRole('combobox', {name: 'Access decision', exact: true})).toHaveValue('revoke');
    await page.getByLabel('Reason for access change').fill('Synthetic browser reviewer revocation');
    await page.getByRole('button', {name: 'Record access change'}).click();
    await expect(page.getByRole('status').filter({hasText: 'Reviewer access revoked'})).toBeVisible();
    // Focus renewal updates the open shell, without a fresh login or clearing local work.
    await reporter.evaluate(() => window.dispatchEvent(new Event('focus')));
    await expect(reporter.getByRole('heading', {name: 'This page is not available'})).toBeVisible();
    expect((await reporter.request.get('/api/v1/cases?site_id=' + (await (await reporter.request.get('/api/v1/session')).json()).data.memberships[0].site_id)).status()).toBe(403);
    await page.screenshot({path: path.join(root, 'docs/ui/access-desktop.png'), fullPage: true});
    await page.getByRole('link', {name: 'Settings', exact: true}).click();
    await expect(page.getByRole('heading', {name: 'Role permissions'})).toBeVisible();
    await expect(page.getByRole('heading', {name: 'Approved configuration'})).toBeVisible();
    await page.setViewportSize({width: 360, height: 800});
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    await page.screenshot({path: path.join(root, 'docs/ui/access-policy-mobile.png'), fullPage: true});
  } finally {await other.close()}
});

test('contractor sees assigned work and reporter cannot enter access administration', async ({browser}) => {
  for (const role of ['contractor', 'reporter']) {
    const context = await browser.newContext(); const page = await context.newPage();
    try {
      await login(page, role);
      if (role === 'contractor') {
        await expect(page).toHaveURL('/app/tasks');
        await expect(page.getByRole('link', {name: 'Report', exact: true})).toHaveCount(0);
        await page.goto('/app/report');
        await expect(page.getByRole('heading', {name: 'This page is not available'})).toBeVisible();
      }
      await page.goto('/console/access');
      await expect(page.getByRole('heading', {name: 'This page is not available'})).toBeVisible();
    } finally {await context.close()}
  }
});
