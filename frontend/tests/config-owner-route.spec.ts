import {test, expect} from '@playwright/test';

const siteId = 'b2222222-2222-4222-8222-222222222222';
const userId = 'a1111111-1111-4111-8111-111111111111';

test('Site config owner without field, reviewer, or admin roles can open /console/settings', async ({page}) => {
  await page.route('**/api/v1/auth/config', (route) =>
    route.fulfill({json: {data: {mode: 'local'}}}),
  );
  await page.route('**/api/v1/session/status', (route) =>
    route.fulfill({json: {data: {authenticated: true}}}),
  );
  await page.route('**/api/v1/session', (route) =>
    route.fulfill({
      json: {
        data: {
          id: userId,
          identifier: 'owner@shield.demo',
          display_name: 'Site Config Owner',
          csrf_token: 'fixture-csrf',
          memberships: [
            {
              site_id: siteId,
              site_name: 'Demo corridor A',
              role: 'config_owner',
              capabilities: ['settings.read', 'settings.approve'],
            },
          ],
        },
      },
    }),
  );
  await page.route('**/api/v1/access/policy?**', (route) =>
    route.fulfill({
      json: {
        data: {
          site: {id: siteId, name: 'Demo corridor A'},
          users: [],
          history: [],
          roles: [],
        },
      },
    }),
  );
  await page.route(`**/api/v1/sites/${siteId}/configuration`, (route) =>
    route.fulfill({
      json: {
        data: {
          version: 1,
          configuration: {
            categories: [{code: 'dust_event', label: 'Suspected dust event'}],
            action_types: [{code: 'road_cleaning_recorded', label: 'Road cleaning recorded'}],
            inspection_due_hours: 24,
            mitigation_due_hours: 48,
            response_contact: '',
            features: {},
          },
          proposals: [],
          publications: [],
        },
      },
    }),
  );

  await page.goto('/console/settings');
  await expect(page.getByRole('heading', {name: 'Access not configured'})).toHaveCount(0);
  await expect(page.getByRole('heading', {name: 'Approved configuration'})).toBeVisible();
  await expect(page.getByRole('link', {name: 'Settings', exact: true})).toBeVisible();

  await page.goto('/console/access');
  await expect(page.getByRole('heading', {name: 'This page is not available'})).toBeVisible();
});
