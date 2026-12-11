import { test, expect } from '@playwright/test';
import { login, post } from './exam-helpers';

const url = (path: string) => (process.env.E2E_SUBPATH || '') + path;

test('organizer edits an unpublished session and deletes a cancelled session', async ({ page }) => {
  test.setTimeout(120000);
  await login(page);
  const title = `Session edit and delete ${Date.now()}`;
  const course = await post<{ id: number }>(page, 'courses/', {
    title, published: true, delivery_mode: 'scheduled', venue: 'onsite',
  });
  // Sessions are added while the training is published; this one ended before the test began.
  await post(page, `courses/${course.id}/sessions/`, {
    title: 'Past session', location: 'Old room', capacity: 20,
    starts_at: new Date(Date.now() - 50 * 3600000).toISOString(), ends_at: new Date(Date.now() - 49 * 3600000).toISOString(),
  });
  await page.goto(url(`/authoring/${course.id}`));
  const local = (hours: number) => {
    const date = new Date(Date.now() + hours * 3600000);
    return new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
  };
  for (const [name, offset] of [['Keep session', 48], ['Remove session', 72]] as const) {
    await page.getByRole('button', { name: 'Add session', exact: true }).click();
    const dialog = page.getByRole('dialog', { name: 'Add session', exact: true });
    await dialog.getByLabel('Session name', { exact: true }).fill(name);
    await dialog.getByLabel('Location', { exact: true }).fill('Original room');
    await dialog.getByLabel('Session starts', { exact: true }).fill(local(offset));
    await dialog.getByLabel('Session ends', { exact: true }).fill(local(offset + 1));
    await dialog.getByRole('button', { name: 'Save session', exact: true }).click();
    await expect(dialog).toHaveCount(0);
  }
  await expect(page.locator('.session-card')).toHaveCount(3);

  await page.getByRole('button', { name: 'Course settings', exact: true }).click();
  const settings = page.getByRole('dialog', { name: 'Course settings', exact: true });
  await settings.getByLabel('Visible to learners', { exact: true }).uncheck();
  await settings.getByRole('button', { name: 'Save course', exact: true }).click();
  await expect(settings).toHaveCount(0);
  await expect(page.locator('.training-title')).toContainText('Draft');
  await expect(page.getByRole('button', { name: 'Add session', exact: true })).toBeDisabled();

  const keep = page.locator('.session-card').filter({ hasText: 'Keep session' });
  const remove = page.locator('.session-card').filter({ hasText: 'Remove session' });
  // Edit is a button on the card itself; the menu holds only what ends a session.
  await expect(keep.getByRole('button', { name: 'Edit', exact: true })).toBeVisible();
  await keep.getByLabel('More actions for Keep session', { exact: true }).click();
  await expect(keep.locator('.course-more-panel').getByRole('button', { name: 'Cancel session', exact: true })).toBeVisible();
  await expect(keep.locator('.course-more-panel').getByRole('button', { name: 'Edit', exact: true })).toHaveCount(0);
  await expect(keep.getByRole('button', { name: 'Delete session', exact: true })).toHaveCount(0);
  await page.keyboard.press('Escape');
  await keep.getByRole('button', { name: 'Edit', exact: true }).click();
  const editor = page.getByRole('dialog', { name: 'Edit session', exact: true });
  await editor.getByLabel('Location', { exact: true }).fill('Corrected room');
  await editor.getByRole('button', { name: 'Save session', exact: true }).click();
  await expect(editor).toHaveCount(0);
  await expect(keep.locator('.session-location')).toHaveText('Corrected room');
  await page.reload();
  await expect(keep.locator('.session-location')).toHaveText('Corrected room');

  await remove.getByLabel('More actions for Remove session', { exact: true }).click();
  await expect(remove.getByRole('button', { name: 'Delete session', exact: true })).toHaveCount(0);
  await remove.getByRole('button', { name: 'Cancel session', exact: true }).click();
  const cancellation = page.getByRole('dialog', { name: 'Cancel session', exact: true });
  await cancellation.getByRole('button', { name: 'Confirm cancellation', exact: true }).click();
  await expect(cancellation).toHaveCount(0);
  await expect(remove).toContainText('Cancelled');
  await remove.getByLabel('More actions for Remove session', { exact: true }).click();
  await remove.getByRole('button', { name: 'Delete session', exact: true }).click();
  const deletion = page.getByRole('dialog', { name: 'Delete session', exact: true });
  await expect(deletion.getByRole('heading', { name: 'Remove session', exact: true })).toBeVisible();
  await expect(deletion).toContainText('Delete this cancelled session? This cannot be undone.');
  await deletion.getByRole('button', { name: 'Cancel', exact: true }).click();
  await expect(deletion).toHaveCount(0);
  await expect(remove).toBeVisible();
  await remove.getByLabel('More actions for Remove session', { exact: true }).click();
  await remove.getByRole('button', { name: 'Delete session', exact: true }).click();
  const deleted = page.waitForResponse(response => response.request().method() === 'DELETE'
    && new URL(response.url()).pathname.startsWith(url(`/api/courses/${course.id}/sessions/`)));
  await deletion.getByRole('button', { name: 'Delete session', exact: true }).click();
  expect((await deleted).status()).toBe(204);
  await expect(deletion).toHaveCount(0);
  await expect(remove).toHaveCount(0);
  await page.reload();
  await expect(remove).toHaveCount(0);
  await expect(page.locator('.session-card')).toHaveCount(2);
  await expect(keep.locator('.session-location')).toHaveText('Corrected room');

  // A session that has ended can still be corrected; nothing is left to cancel or delete, so it has no menu.
  const past = page.locator('.session-card').filter({ hasText: 'Past session' });
  await expect(past.getByLabel('More actions for Past session', { exact: true })).toHaveCount(0);
  await past.getByRole('button', { name: 'Edit', exact: true }).click();
  await editor.getByLabel('Location', { exact: true }).fill('Corrected old room');
  await editor.getByRole('button', { name: 'Save session', exact: true }).click();
  await expect(editor).toHaveCount(0);
  await expect(past.locator('.session-location')).toHaveText('Corrected old room');
});
