import { expect, test } from '@playwright/test';
import { csrfHeaders, login, post } from './exam-helpers';

const url = (path: string) => (process.env.E2E_SUBPATH || '') + path;

test('self-paced registration links remain usable when clipboard access fails', async ({ page }) => {
  await page.addInitScript(() => {
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: { writeText: () => Promise.reject(new Error('Clipboard unavailable')) },
    });
  });
  await login(page);
  const course = await post<{ id: number }>(page, 'courses/', {
    title: `Manual registration sharing ${Date.now()}`, delivery_mode: 'self_paced', published: true,
    blocks: [{ type: 'text', text: 'Read the registration sharing lesson.' }],
  });
  await page.goto(url(`/authoring?course=${course.id}&action=edit`));
  const settings = page.getByRole('dialog', { name: 'Course settings', exact: true });
  await settings.locator('details.course-options > summary').click();
  const registration = settings.getByRole('region', { name: 'Registration link', exact: true });
  await registration.getByRole('button', { name: 'Show registration link', exact: true }).click();
  const open = registration.getByRole('link', { name: 'Open page', exact: true });
  await expect(open).toBeVisible();
  const original = await open.getAttribute('href');
  expect(original).toBeTruthy();
  await registration.getByRole('button', { name: 'Copy link', exact: true }).click();
  const manual = registration.getByRole('textbox', { name: 'Registration link', exact: true });
  await expect(manual).toHaveValue(original!);
  await expect(manual).toHaveAttribute('readonly', '');
  await expect(registration.getByRole('button', { name: 'Copied', exact: true })).toHaveCount(0);
  await manual.focus();
  expect(await manual.evaluate(input => input instanceof HTMLInputElement && input.selectionStart === 0 && input.selectionEnd === input.value.length)).toBe(true);
  for (const width of [390, 768, 1440]) {
    await page.setViewportSize({ width, height: 900 });
    expect(await settings.evaluate(element => element.scrollWidth <= element.clientWidth)).toBe(true);
  }
  await registration.getByLabel('More actions for Registration link', { exact: true }).click();
  await registration.getByRole('button', { name: 'Create new link', exact: true }).click();
  const confirmation = page.getByRole('dialog', { name: 'Create new link', exact: true });
  await expect(confirmation).toContainText('The old registration link will stop working immediately.');
  await confirmation.getByRole('button', { name: 'Cancel', exact: true }).click();
  const headers = await csrfHeaders(page);
  const lookup = (link: string) => page.request.post(url('/api/registration/lookup/'), { headers, data: { key: new URL(link).hash.slice(1) } });
  expect((await lookup(original!)).status()).toBe(200);
  await registration.getByLabel('More actions for Registration link', { exact: true }).click();
  await registration.getByRole('button', { name: 'Create new link', exact: true }).click();
  const endpoint = '**' + url(`/api/courses/${course.id}/registration-link/`);
  await page.route(endpoint, route => route.fulfill({ status: 503, json: { detail: 'Link replacement failed.' } }));
  await confirmation.getByRole('button', { name: 'Create new link', exact: true }).click();
  await expect(confirmation.getByRole('alert')).toHaveText('Link replacement failed.');
  expect((await lookup(original!)).status()).toBe(200);
  await page.unroute(endpoint);
  await confirmation.getByRole('button', { name: 'Create new link', exact: true }).click();
  await expect(confirmation).toHaveCount(0);
  await expect(open).not.toHaveAttribute('href', original!);
  expect((await lookup(original!)).status()).toBe(404);
  await registration.getByRole('button', { name: 'Copy link', exact: true }).click();
  const replacement = await open.getAttribute('href');
  await expect(manual).toHaveValue(replacement!);
  expect((await lookup(replacement!)).status()).toBe(200);
});
