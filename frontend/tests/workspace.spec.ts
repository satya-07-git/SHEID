import {test, expect, type Page} from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';
const root = path.resolve(import.meta.dirname, '../..');
const credentials = JSON.parse(fs.readFileSync(path.join(root, '.runtime/demo-accounts.json'), 'utf8'));
async function login(page: Page, actor = 'reporter') {
  await page.goto('/login');
  await page.getByLabel('Identifier', {exact: true}).fill(actor + '@shield.demo');
  await page.getByLabel('Password', {exact: true}).fill(credentials.password);
  await page.getByRole('button', {name: 'Sign in', exact: true}).click();
  await expect(page).not.toHaveURL(/\/login$/);
}

test('Storage failure: navigation, browser back and sign-out preserve unsaved field edits when cancelled', async ({page}) => {
  await login(page);
  await page.getByRole('button', {name: 'No photo / unsafe to capture'}).click();
  await page.evaluate(() => {
    const original = IDBObjectStore.prototype.put;
    (window as any).restoreStorage = () => { IDBObjectStore.prototype.put = original; };
    IDBObjectStore.prototype.put = function (...args: any[]) {
      if (this.name === 'drafts') throw new DOMException('Storage unavailable', 'QuotaExceededError');
      return original.apply(this, args as any);
    };
  });
  await page.getByLabel(/Landmark/).fill('SYNTHETIC unsaved recovery');
  const note = 'Keep the latest edits when device storage fails.';
  await page.getByLabel(/What did you observe/).fill(note);
  await expect(page.getByRole('alert')).toContainText('Could not save');
  const dismiss = async () => {
    const dialog = await page.waitForEvent('dialog');
    expect(dialog.message()).toContain('not been saved');
    await dialog.dismiss();
  };
  await Promise.all([dismiss(), page.getByRole('link', {name: 'My reports', exact: true}).click()]);
  await expect(page).toHaveURL('/app/report');
  await expect(page.getByLabel(/What did you observe/)).toHaveValue(note);
  await Promise.all([dismiss(), page.getByRole('button', {name: 'Sign out'}).click()]);
  await expect(page).toHaveURL('/app/report');
  await Promise.all([dismiss(), page.goBack()]);
  await expect(page).toHaveURL('/app/report');
  await expect(page.getByLabel(/What did you observe/)).toHaveValue(note);
  await page.evaluate(() => (window as any).restoreStorage());
  await page.getByRole('button', {name: 'Save report on this device'}).click();
  await expect(page).toHaveURL(/\/app\/reports\//);
});

test('Keyboard and small-screen workspace: focus, active page, readiness and reflow', async ({page}) => {
  await page.goto('/login');
  await expect(page.getByRole('heading', {name: 'Sign in to SHIELD'})).toBeVisible();
  await page.keyboard.press('Tab');
  await expect(page.getByRole('link', {name: 'Skip to main content'})).toBeFocused();
  await page.keyboard.press('Enter');
  await expect(page.locator('#main')).toBeFocused();
  await login(page);
  await expect(page.getByRole('link', {name: 'Report', exact: true})).toHaveAttribute('aria-current', 'page');
  await page.getByText('Field readiness', {exact: true}).click();
  await expect(page.getByText('Server sending still requires a valid session.', {exact: false})).toBeVisible();
  await expect(page.getByText('Device storage', {exact: true})).toBeVisible();
  await page.getByRole('button',{name:'No photo / unsafe to capture'}).click();
  await expect(page.getByRole('combobox',{name:'Category',exact:true})).toBeFocused();
  await page.setViewportSize({width: 360, height: 800});
  for (const route of ['/app/report', '/app/reports', '/app/sync', '/help', '/privacy']) {
    await page.goto(route);
    await expect(page.locator('h1')).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  }
});

test('Review workspace: case stage, readable owner, queue freshness and narrow-screen case actions', async ({page}) => {
  await login(page, 'reviewer');
  await expect(page.locator('.queue-note')).toContainText('Updated');
  await page.locator('.queue-row').first().click();
  await expect(page.locator('.case-journey [aria-current=step]')).toHaveCount(1);
  for (const width of [720, 360]) {
    await page.setViewportSize({width, height: 800});
    await expect(page.getByRole('heading', {name: 'Next permitted action'})).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  }
});

test('Idle automatic sync does not repeatedly refresh field tasks', async ({page}) => {
  await page.clock.install();
  await login(page, 'contractor');
  await expect(page.locator('.field-checklist').getByText('Prepared', {exact: true})).toBeVisible();
  await expect(page.getByRole('heading', {name: 'My tasks', exact: true})).toBeVisible();
  await page.waitForLoadState('networkidle');
  let refreshes = 0;
  page.on('request', request => {if (/\/api\/v1\/(bootstrap|tasks\?mine=true)/.test(request.url())) refreshes++;});
  await page.clock.fastForward(45000);
  // A queued user action is the trigger for work; an empty outbox needs no task/config requests.
  await page.waitForTimeout(100);
  expect(refreshes).toBe(0);
});

test('Idle field readiness expires without inventing a successful refresh', async ({page}) => {
  await page.clock.install();
  await login(page);
  await expect(page.locator('.field-checklist').getByText('Prepared', {exact: true})).toBeVisible();
  await page.clock.fastForward(24 * 3600000 + 1000);
  await expect(page.locator('.field-checklist').getByText('Preparation needed', {exact: true})).toBeVisible();
  await page.getByText('Field readiness', {exact: true}).click();
  await expect(page.getByText('Sign in online to renew', {exact: false})).toBeVisible();
  await expect(page.locator('.sync-freshness')).toContainText('Last successful sync: not yet');
});

test('Refused sign-out with queued work keeps the unsaved-edit warning active',async({page,context})=>{
 await login(page);await expect(page.locator('.field-checklist').getByText('Prepared',{exact:true})).toBeVisible();
 await context.setOffline(true);await page.getByRole('button',{name:'No photo / unsafe to capture'}).click();await page.getByLabel(/Landmark/).fill('SYNTHETIC queued before sign-out refusal');await page.getByRole('button',{name:'Save report on this device'}).click();
 await page.getByRole('link',{name:'Report',exact:true}).click();await page.getByRole('button',{name:'No photo / unsafe to capture'}).click();
 await page.evaluate(()=>{const original=IDBObjectStore.prototype.put;IDBObjectStore.prototype.put=function(...args:any[]){if(this.name==='drafts')throw new DOMException('Fixture storage failure','QuotaExceededError');return original.apply(this,args as any)}});
 await page.getByLabel(/What did you observe/).fill('Latest unsaved note must retain its leave warning.');await expect(page.getByRole('alert')).toContainText('Could not save');
 let unexpected=false;const accept=async(dialog:any)=>{unexpected=true;await dialog.accept()};page.on('dialog',accept);
 await page.getByRole('button',{name:'Sign out'}).click();await expect(page.getByRole('status').filter({hasText:'Pending evidence remains'})).toBeVisible();expect(unexpected).toBe(false);page.off('dialog',accept);
 const warning=page.waitForEvent('dialog');const click=page.getByRole('link',{name:'My reports',exact:true}).click();const dialog=await warning;expect(dialog.message()).toContain('not been saved');await dialog.dismiss();await click;
 await expect(page.getByLabel(/What did you observe/)).toHaveValue('Latest unsaved note must retain its leave warning.');
});
