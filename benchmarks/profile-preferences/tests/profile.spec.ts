import { expect, test, type Page } from '@playwright/test';

async function defaults(page: Page) {
  await page.goto('/profile');
  await page.getByRole('textbox', { name: 'Display name', exact: true }).fill('John Doe');
  await page.getByRole('textbox', { name: 'Email', exact: true }).fill('john@example.test');
  await page.getByRole('radiogroup', { name: 'Theme', exact: true }).getByRole('radio', { name: 'Light', exact: true }).check();
  await page.getByRole('checkbox', { name: 'Email notifications', exact: true }).uncheck();
  await page.getByRole('button', { name: 'Save', exact: true }).click();
  await expect(page.getByRole('status')).toHaveText('Profile saved');
}

// Restore only through the public UI; each evaluation also uses a fresh database.
test.afterEach(async ({ page }) => { await defaults(page); });

test('SCN-PRO-01: Show stored defaults', async ({ page }) => {
  await page.goto('/profile');
  await expect(page.getByRole('textbox', { name: 'Display name', exact: true })).toHaveValue('John Doe');
  await expect(page.getByRole('textbox', { name: 'Email', exact: true })).toHaveValue('john@example.test');
  await expect(page.getByRole('radiogroup', { name: 'Theme', exact: true }).getByRole('radio', { name: 'Light', exact: true })).toBeChecked();
  await expect(page.getByRole('checkbox', { name: 'Email notifications', exact: true })).not.toBeChecked();
});

test('SCN-PRO-02: Save preferences and restore them after refresh', async ({ page }) => {
  await page.goto('/profile');
  await page.getByRole('textbox', { name: 'Display name', exact: true }).fill('  Zhang San  ');
  await page.getByRole('textbox', { name: 'Email', exact: true }).fill('zhang@example.test');
  await page.getByRole('radiogroup', { name: 'Theme', exact: true }).getByRole('radio', { name: 'Dark', exact: true }).check();
  await page.getByRole('checkbox', { name: 'Email notifications', exact: true }).check();
  await page.getByRole('button', { name: 'Save', exact: true }).click();
  await expect(page.getByRole('status')).toHaveText('Profile saved');
  await page.reload();
  await expect(page.getByRole('textbox', { name: 'Display name', exact: true })).toHaveValue('Zhang San');
  await expect(page.getByRole('textbox', { name: 'Email', exact: true })).toHaveValue('zhang@example.test');
  await expect(page.getByRole('radiogroup', { name: 'Theme', exact: true }).getByRole('radio', { name: 'Dark', exact: true })).toBeChecked();
  await expect(page.getByRole('checkbox', { name: 'Email notifications', exact: true })).toBeChecked();
});

test('SCN-PRO-03: Reject whitespace-only name without persisting any changes', async ({ page }) => {
  await page.goto('/profile');
  await page.getByRole('textbox', { name: 'Display name', exact: true }).fill('   ');
  await page.getByRole('textbox', { name: 'Email', exact: true }).fill('changed@example.test');
  await page.getByRole('button', { name: 'Save', exact: true }).click();
  await expect(page.getByRole('alert')).toHaveText('Display name is required');
  await expect(page.getByRole('status').filter({ hasText: 'Profile saved' })).toHaveCount(0);
  await page.reload();
  await expect(page.getByRole('textbox', { name: 'Display name', exact: true })).toHaveValue('John Doe');
  await expect(page.getByRole('textbox', { name: 'Email', exact: true })).toHaveValue('john@example.test');
});

test('SCN-PRO-04: Reject malformed email without saving other fields', async ({ page }) => {
  await page.goto('/profile');
  await page.getByRole('textbox', { name: 'Display name', exact: true }).fill('Zhang San');
  await page.getByRole('textbox', { name: 'Email', exact: true }).fill('invalid');
  await page.getByRole('button', { name: 'Save', exact: true }).click();
  await expect(page.getByRole('alert')).toHaveText('Enter a valid email');
  await expect(page.getByRole('status').filter({ hasText: 'Profile saved' })).toHaveCount(0);
  await page.reload();
  await expect(page.getByRole('textbox', { name: 'Display name', exact: true })).toHaveValue('John Doe');
  await expect(page.getByRole('textbox', { name: 'Email', exact: true })).toHaveValue('john@example.test');
});
