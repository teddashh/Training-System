import { test, expect } from '@playwright/test';
import { login, post } from './exam-helpers';

const base = process.env.E2E_SUBPATH || '';
const localDay = (instant: Date) => new Date(+instant + 8 * 3600_000).toISOString().slice(0, 10);
test.use({ timezoneId: 'Asia/Taipei' });

test('session calendars honor enrollment, local date overlap and organizer edits', async ({ page, browser }) => {
  test.setTimeout(180_000);
  await login(page);
  const stamp = Date.now();
  const course = await post<{id: number}>(page, 'courses/', {
    title: 'Night shift ' + stamp, published: true, delivery_mode: 'scheduled', venue: 'onsite',
  });
  const start = new Date(stamp + 10 * 86400_000);
  start.setUTCHours(15, 30, 0, 0);
  async function add(title: string, offset: number) {
    return post<{id: number}>(page, 'courses/' + course.id + '/sessions/', {
      title, starts_at: new Date(+start + offset).toISOString(), ends_at: new Date(+start + offset + 3600_000).toISOString(),
      location: 'Room A', time_zone: 'America/Chicago', capacity: 20,
    });
  }
  const other = 'Other workshop ' + stamp;
  const title = 'Overnight ' + stamp;
  await add(other, -7200_000);
  const own = await add(title, 0);
  const today = localDay(start);
  const tomorrow = localDay(new Date(+start + 3600_000));

  await page.goto(base + '/authoring');
  await page.getByRole('button', { name: 'Training calendar', exact: true }).click();
  const calendar = page.getByRole('dialog', { name: 'Training calendar' });
  const date = calendar.getByLabel('Date', { exact: true });
  const events = calendar.locator('.calendar-event');
  // Jumping from a month to a particular date is an immediate filter.
  await date.fill(tomorrow);
  await expect(calendar.getByRole('button', { name: 'Day', exact: true })).toHaveAttribute('aria-pressed', 'true');
  await expect(events.filter({ hasText: other })).toHaveCount(0);
  await date.fill(today);
  await expect(events.filter({ hasText: other })).toHaveCount(1);
  const entry = events.filter({ hasText: title });
  await expect(entry.locator('.time-zone-row')).toHaveCount(2);
  await calendar.getByRole('button', { name: 'Next', exact: true }).click();
  await expect(date).toHaveValue(tomorrow);
  await expect(events.filter({ hasText: other })).toHaveCount(0);
  await entry.getByRole('button', { name: 'Edit session' }).click();
  const editor = page.getByRole('dialog', { name: 'Edit session' });
  await editor.getByLabel('Location', { exact: true }).fill('Revised venue');
  await editor.getByRole('button', { name: 'Save session' }).click();
  await expect(editor).toHaveCount(0);
  await expect(entry).toContainText('Revised venue');
  await calendar.getByRole('button', { name: 'Week', exact: true }).click();
  await expect(calendar.locator('.calendar-day')).toHaveCount(7);
  await calendar.getByRole('button', { name: 'Month', exact: true }).click();
  await calendar.locator('[data-date="' + tomorrow + '"]').press('Enter');
  await expect(calendar.getByRole('button', { name: 'Day', exact: true })).toBeFocused();
  await expect(calendar.getByRole('button', { name: 'Day', exact: true })).toHaveAttribute('aria-pressed', 'true');

  await page.goto(base + '/courses');
  await page.getByRole('button', { name: 'Training calendar', exact: true }).click();
  await date.fill(today);
  await entry.getByRole('button', { name: 'View sessions' }).click();
  await expect(page.locator('input[name=session][value="' + own.id + '"]')).toBeChecked();

  const learner = await browser.newPage({ baseURL: new URL(page.url()).origin, timezoneId: 'Asia/Taipei' });
  try {
    await login(learner, 'learner1@example.com');
    await post(learner, 'courses/' + course.id + '/enroll/', { session: own.id, revision: 0, time_zone: 'Asia/Taipei' });
    await learner.goto(base + '/my-training');
    await learner.getByRole('button', { name: 'Training calendar', exact: true }).click();
    const mine = learner.getByRole('dialog', { name: 'Training calendar' });
    await mine.getByLabel('Date', { exact: true }).fill(today);
    await mine.getByRole('button', { name: 'Day', exact: true }).click();
    await expect(mine).toContainText(title);
    await expect(mine).not.toContainText(other);
    await expect(mine.getByRole('button', { name: 'Edit session' })).toHaveCount(0);
    for (const width of [1440, 768, 390, 320]) {
      await learner.setViewportSize({ width, height: 844 });
      for (const view of ['Month', 'Week', 'Day']) {
        await mine.getByRole('button', { name: view, exact: true }).click();
        expect(await mine.evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1);
      }
    }
    await mine.locator('.calendar-event').filter({ hasText: title }).getByRole('button', { name: 'View sessions' }).click();
    await expect(learner.locator('.session-card.is-reserved')).toContainText(title);
  } finally { await learner.close(); }
});
