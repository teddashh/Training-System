import { test, expect } from '@playwright/test';
import { login } from './exam-helpers';

test('choose a country, review a lesson and add linked drafts once', async ({ page }) => {
  await login(page);
  await page.goto((process.env.E2E_SUBPATH || '') + '/settings');
  await page.getByRole('button', { name: 'Browse courses' }).click();
  const dialog = page.getByRole('dialog');
  await expect(dialog.getByText('Verify a vendor’s new payment instructions')).toBeVisible();
  await dialog.getByLabel('Country').selectOption('TW');
  const title = '製造現場的跨班交接與工單追蹤';
  const row = dialog.locator('article').filter({ hasText: title });
  await row.locator('summary').click();
  await expect(row.locator('h3')).toHaveCount(3);
  await expect(row.locator('ol > li')).toHaveCount(5);
  for (const width of [390, 768, 1440]) {
    await page.setViewportSize({ width, height: 850 });
    expect(await dialog.evaluate(node => node.scrollWidth <= node.clientWidth)).toBe(true);
  }
  await row.getByRole('checkbox').check();
  await dialog.getByRole('button', { name: 'Add drafts (1)' }).click();
  await expect(dialog.getByRole('status')).toContainText('1 course');
  await expect(row.getByRole('checkbox')).toBeDisabled();
  await page.reload();
  await page.getByRole('button', { name: 'Browse courses' }).click();
  await dialog.getByLabel('Country').selectOption('TW');
  await expect(row.getByRole('checkbox')).toBeDisabled();
});
