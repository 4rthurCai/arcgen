import { expect, test } from '@playwright/test';

test.beforeEach(async ({ page }) => { await page.goto('/catalog'); });

test('SCN-CAT-01: Show the complete catalog', async ({ page }) => {
  const table = page.getByRole('table', { name: 'Catalog', exact: true });
  await expect(table.getByRole('row')).toHaveCount(5);
  const rows = [
    ['Amber Lamp', 'Lighting', '25.00'], ['Birch Desk', 'Furniture', '120.00'],
    ['Cedar Chair', 'Furniture', '45.00'], ['Dune Lamp', 'Lighting', '30.00'],
  ];
  for (const [index, cells] of rows.entries()) {
    await expect(table.getByRole('row').nth(index + 1).getByRole('cell')).toHaveText(cells);
  }
});

test('SCN-CAT-02: Combine category and case-insensitive search', async ({ page }) => {
  await page.getByRole('textbox', { name: 'Search', exact: true }).fill('  LAMP  ');
  await page.getByRole('combobox', { name: 'Category', exact: true }).selectOption({ label: 'Lighting' });
  await page.getByRole('button', { name: 'Apply', exact: true }).click();
  const table = page.getByRole('table', { name: 'Catalog', exact: true });
  await expect(table.getByRole('row')).toHaveCount(3);
  await expect(table.getByRole('cell', { name: 'Amber Lamp', exact: true })).toBeVisible();
  await expect(table.getByRole('cell', { name: 'Dune Lamp', exact: true })).toBeVisible();
  await page.getByRole('combobox', { name: 'Category', exact: true }).selectOption({ label: 'Furniture' });
  await page.getByRole('button', { name: 'Apply', exact: true }).click();
  await expect(table.getByRole('row')).toHaveCount(1);
  await expect(page.getByRole('status')).toHaveText('No matching items');
});

test('SCN-CAT-03: Clear filters after an empty result', async ({ page }) => {
  await page.getByRole('textbox', { name: 'Search', exact: true }).fill('nonexistent');
  await page.getByRole('button', { name: 'Apply', exact: true }).click();
  await expect(page.getByRole('status')).toHaveText('No matching items');
  await page.getByRole('button', { name: 'Clear', exact: true }).click();
  await expect(page.getByRole('textbox', { name: 'Search', exact: true })).toHaveValue('');
  await expect(page.getByRole('combobox', { name: 'Category', exact: true }).locator('option:checked')).toHaveText('All');
  await expect(page.getByRole('table', { name: 'Catalog', exact: true }).getByRole('row')).toHaveCount(5);
  await expect(page.getByRole('status').filter({ hasText: /^No matching items$/ })).toHaveCount(0);
});

test('SCN-CAT-04: Filter state survives refresh', async ({ page }) => {
  await page.getByRole('textbox', { name: 'Search', exact: true }).fill('birch');
  await page.getByRole('button', { name: 'Apply', exact: true }).click();
  await expect(page.getByRole('table', { name: 'Catalog', exact: true }).getByRole('row')).toHaveCount(2);
  await page.reload();
  await expect(page.getByRole('textbox', { name: 'Search', exact: true })).toHaveValue('birch');
  await expect(page.getByRole('table', { name: 'Catalog', exact: true }).getByRole('row')).toHaveCount(2);
  await expect(page.getByRole('cell', { name: 'Birch Desk', exact: true })).toBeVisible();
});
