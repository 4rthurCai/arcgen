import { expect, test } from '@playwright/test';

test('SCN-ORD-01: List all orders and their statuses', async ({ page }) => {
  await page.goto('/orders');
  const table = page.getByRole('table', { name: 'Orders', exact: true });
  await expect(table.getByRole('row')).toHaveCount(4);
  for (const [id, status, total] of [['ORD-101', 'Pending', '31.00'], ['ORD-102', 'Shipped', '18.00'], ['ORD-103', 'Cancelled', '8.00']]) {
    const row = table.getByRole('row').filter({ has: page.getByRole('link', { name: id, exact: true }) });
    await expect(row.getByRole('cell', { name: status, exact: true })).toBeVisible();
    await expect(row.getByRole('cell', { name: total, exact: true })).toBeVisible();
    await expect(row.getByRole('link', { name: id, exact: true })).toHaveAttribute('href', `/orders/${id}`);
  }
});

test('SCN-ORD-02: Navigate to details and verify line totals', async ({ page }) => {
  await page.goto('/orders');
  await page.getByRole('link', { name: 'ORD-101', exact: true }).click();
  await expect(page).toHaveURL(/\/orders\/ORD-101$/);
  await expect(page.getByRole('heading', { name: 'Order ORD-101', exact: true })).toBeVisible();
  const table = page.getByRole('table', { name: 'Line items', exact: true });
  await expect(table.getByRole('row')).toHaveCount(3);
  for (const [item, quantity, price, total] of [['Notebook', '2', '12.50', '25.00'], ['Pen', '3', '2.00', '6.00']]) {
    const row = table.getByRole('row').filter({ has: page.getByRole('cell', { name: item, exact: true }) });
    await expect(row.getByRole('cell')).toHaveText([item, quantity, price, total]);
  }
  await expect(page.getByText('Total: 31.00', { exact: true })).toBeVisible();
  await page.getByRole('link', { name: 'Back to orders', exact: true }).click();
  await expect(page).toHaveURL(/\/orders$/);
});

test('SCN-ORD-03: Direct detail URL survives refresh', async ({ page }) => {
  await page.goto('/orders/ORD-102');
  await expect(page.getByRole('heading', { name: 'Order ORD-102', exact: true })).toBeVisible();
  await page.reload();
  await expect(page.getByRole('heading', { name: 'Order ORD-102', exact: true })).toBeVisible();
  await expect(page.getByText('Status: Shipped', { exact: true })).toBeVisible();
  await expect(page.getByText('Total: 18.00', { exact: true })).toBeVisible();
});

test('SCN-ORD-04: Unknown identifier shows an error without stale details', async ({ page }) => {
  await page.goto('/orders/ORD-101');
  await expect(page.getByRole('heading', { name: 'Order ORD-101', exact: true })).toBeVisible();
  await page.goto('/orders/ORD-999');
  await expect(page.getByRole('alert')).toHaveText('Order not found');
  await expect(page.getByRole('table', { name: 'Line items', exact: true })).toHaveCount(0);
  await expect(page.getByRole('heading', { name: 'Order ORD-101', exact: true })).toHaveCount(0);
  await page.getByRole('link', { name: 'Back to orders', exact: true }).click();
  await expect(page).toHaveURL(/\/orders$/);
});
