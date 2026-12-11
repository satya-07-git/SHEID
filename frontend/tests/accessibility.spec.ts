import {test, expect, type Page} from '@playwright/test';
import AxeBuilder from '@axe-core/playwright';
import fs from 'node:fs';
import path from 'node:path';

const root = path.resolve(import.meta.dirname, '../..');
const creds = JSON.parse(fs.readFileSync(path.join(root, '.runtime/demo-accounts.json'), 'utf8'));

async function login(page: Page, name: string) {
  await page.goto('/login');
  await page.getByLabel('Identifier', {exact: true}).fill(name + '@shield.demo');
  await page.getByLabel('Password', {exact: true}).fill(creds.password);
  await page.getByRole('button', {name: 'Sign in', exact: true}).click();
  await expect(page).not.toHaveURL(/\/login$/);
}

test('authenticated field shell has no automated axe accessibility violations', async ({page}) => {
  await login(page, 'reporter');
  for (const route of ['/app/report', '/app/reports', '/app/sync']) {
    await page.goto(route);
    await expect(page.locator('h1').first()).toBeVisible();
    const results = await new AxeBuilder({page}).analyze();
    expect(results.violations).toEqual([]);
  }
});

test('authenticated console shell has no automated axe accessibility violations', async ({page}) => {
  await login(page, 'admin');
  for (const route of ['/console/review', '/console/access']) {
    await page.goto(route);
    await expect(page.locator('h1').first()).toBeVisible();
    const results = await new AxeBuilder({page}).analyze();
    expect(results.violations).toEqual([]);
  }
});
