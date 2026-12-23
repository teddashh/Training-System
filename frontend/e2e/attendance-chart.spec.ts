import { expect, test } from '@playwright/test';
import { csrfHeaders, login, post } from './exam-helpers';

const base = process.env.E2E_SUBPATH || '';

test('session attendance compares approved registrations and filters marks without exposing the roster', async ({ page, browser }) => {
  test.setTimeout(120_000);
  await login(page);
  const now = Date.now();
  const course = await post<{id: number}>(page, 'courses/', {
    title: 'Roll call ' + now, published: true, venue: 'onsite', delivery_mode: 'scheduled',
  });
  const path = 'courses/' + course.id + '/';
  const session = await post<{id: number; revision: number}>(page, path + 'sessions/', {
    title: 'Workshop', location: 'Room B', capacity: 20,
    starts_at: new Date(now + 86400_000).toISOString(), ends_at: new Date(now + 90000_000).toISOString(),
  });
  await post(page, path + 'roster/', {
    session: session.id, text: 'learner1@example.com\nlearner2@example.com', notify: false,
  });
  const sessionApi = base + '/api/' + path + 'sessions/' + session.id + '/';
  const changed = await page.request.patch(sessionApi, { headers: await csrfHeaders(page), data: {
    starts_at: new Date(now - 7200_000).toISOString(), ends_at: new Date(now - 3600_000).toISOString(),
    revision: session.revision,
  } });
  expect(changed.status()).toBe(200);
  await page.goto(base + '/authoring/' + course.id);
  const summary = page.getByText('Attendance by session', { exact: true });
  await summary.click({ timeout: 15_000 });
  const workshop = page.locator('.attendance-comparison button').filter({ hasText: 'Workshop' });
  await expect(workshop).toContainText('No record 2');
  await workshop.click();
  const dialog = page.getByRole('dialog', { name: 'Attendance · Workshop' });
  const rows = dialog.locator('.attendance-list li');
  await expect(rows).toHaveCount(2);
  await rows.first().getByRole('button', { name: 'Present' }).click();
  const chart = dialog.getByRole('group', { name: 'Attendance chart' });
  const unmarked = chart.getByRole('button', { name: /No record/ });
  await expect(unmarked).toContainText('50%');
  await unmarked.click();
  await expect(dialog.getByRole('button', { name: 'Mark all present' })).toBeDisabled();
  await expect(rows).toHaveCount(1);
  await rows.getByRole('button', { name: 'Absent' }).click();
  await expect(unmarked).toContainText('0%');
  await expect(rows).toHaveCount(0);
  await unmarked.click();
  await expect(rows).toHaveCount(2);
  for (const width of [390, 1440]) {
    await page.setViewportSize({ width, height: 844 });
    expect(await dialog.evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1);
  }
  await dialog.getByRole('button', { name: 'Done' }).click();
  await expect(workshop).toContainText('Absent 1');
  await expect(workshop).toContainText('Present 1');
  const learner = await browser.newPage({ baseURL: new URL(page.url()).origin });
  try {
    await login(learner, 'learner1@example.com');
    expect((await learner.request.get(sessionApi + 'attendance/')).status()).toBe(403);
    expect((await learner.request.get(base + '/api/' + path + 'training/')).status()).toBe(403);
  } finally { await learner.close(); }
});
