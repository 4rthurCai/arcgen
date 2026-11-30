import { test, expect } from '../harness/acceptance_fixture.cjs';
import type { Page, Route } from 'playwright';

async function holdNext(page: Page, path: string, button: string): Promise<Route> {
  let capture!: (route: Route) => void;
  const intercepted = new Promise<Route>(resolve => { capture = resolve; });
  await page.route('**' + path, capture);
  await page.getByRole('button', {name: button, exact: true}).click();
  return intercepted;
}

test.beforeEach(async ({page}) => {
  await page.goto('/session');
  await expect(page.getByLabel('Identity')).toHaveText('Guest');
});

test('A successful sign-in survives an older guest response', async ({page}) => {
  const stale = await holdNext(page, '/api/session', 'Refresh');
  await page.getByRole('button', {name: 'Sign in'}).click();
  await stale.fulfill({json: {user: null}});
  await expect(page.getByLabel('Reads')).toHaveText('1');
  await expect(page.getByLabel('Identity')).toHaveText('2');
});

test('Signing out survives a session read started during logout', async ({page}) => {
  await page.getByRole('button', {name: 'Sign in'}).click();
  const logout = await holdNext(page, '/api/logout', 'Sign out');
  const stale = await holdNext(page, '/api/session', 'Refresh');
  await logout.fulfill({json: {}});
  await expect(page.getByLabel('Logouts')).toHaveText('1');
  await stale.fulfill({json: {user: {id: 2}}});
  await expect(page.getByLabel('Reads')).toHaveText('1');
  await expect(page.getByLabel('Identity')).toHaveText('Guest');
});

test('A delayed logout response preserves a newer sign-in', async ({page}) => {
  const logout = await holdNext(page, '/api/logout', 'Sign out');
  await page.getByRole('button', {name: 'Sign in'}).click();
  await logout.fulfill({json: {}});
  await expect(page.getByLabel('Logouts')).toHaveText('1');
  await expect(page.getByLabel('Identity')).toHaveText('2');
});

test('An old read failure preserves a newer read and a fresh failure clears it', async ({page}) => {
  const old = await holdNext(page, '/api/session', 'Refresh');
  const latest = await holdNext(page, '/api/session', 'Refresh');
  await latest.fulfill({json: {user: {id: 3}}});
  await expect(page.getByLabel('Identity')).toHaveText('3');
  await old.abort();
  await expect(page.getByLabel('Reads')).toHaveText('2');
  await expect(page.getByLabel('Identity')).toHaveText('3');
  const failing = await holdNext(page, '/api/session', 'Refresh');
  await failing.abort();
  await expect(page.getByLabel('Reads')).toHaveText('3');
  await expect(page.getByLabel('Identity')).toHaveText('Guest');
});
