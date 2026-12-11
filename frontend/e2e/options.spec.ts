import { test, expect } from '@playwright/test';
import { login, setOptions } from './exam-helpers';
import { optionDefaults, optionDefinitions } from '../src/options';

const url = (path: string) => (process.env.E2E_SUBPATH || '') + path;
const legendLabel = 'Legend for answered and unanswered questions';

test('administrator saves the answer legend and retains it after reloading Settings', async ({ page }) => {
  await login(page);
  try {
    await setOptions(page, { answer_legend: false });
    await page.goto(url('/settings'));
    await expect(page.getByRole('heading', { name: 'Settings', exact: true })).toBeVisible();
    const section = page.getByRole('region', { name: 'Options', exact: true });
    await expect(section.getByRole('heading')).toHaveText(['Options', 'Features', 'Exams', 'Sign-in sheets']);
    await expect(section.getByRole('switch')).toHaveCount(9);
    for (const definition of Object.values(optionDefinitions)) {
      await expect(section.getByRole('switch', { name: definition.label, exact: true })).toBeVisible();
    }
    const legend = section.getByRole('switch', { name: legendLabel, exact: true });
    await expect(legend).not.toBeChecked();
    for (const width of [360, 1440]) {
      await page.setViewportSize({ width, height: 900 });
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
      const boxes = await section.getByRole('switch').evaluateAll(inputs => inputs.map(input => {
        const rect = input.getBoundingClientRect();
        return { left: rect.left, width: rect.width };
      }));
      expect(boxes.every(box => box.left === boxes[0].left && box.width === boxes[0].width)).toBe(true);
      const label = await section.getByText(legendLabel, { exact: true }).boundingBox();
      const control = await legend.boundingBox();
      expect(label).not.toBeNull();
      expect(control).not.toBeNull();
      expect(label!.x).toBeGreaterThanOrEqual(control!.x + control!.width);
      if (width === 360) expect(label!.height).toBeGreaterThan(await section.getByText('Video materials', { exact: true }).evaluate(node => node.getBoundingClientRect().height));
    }
    const saved = page.waitForResponse(response => response.url().endsWith('/api/settings/options/') && response.request().method() === 'PUT');
    await legend.click();
    expect((await saved).status()).toBe(200);
    await expect(legend).toBeChecked();
    await expect(legend).toBeEnabled();
    await page.reload();
    await expect(legend).toBeChecked();
  } finally {
    await setOptions(page, { answer_legend: optionDefinitions.answer_legend.default });
    await page.reload();
  }
});

test('a rejected option change displays the server message and preserves the saved value', async ({ page }) => {
  await login(page);
  let finishSave = () => {};
  const held = new Promise<void>(resolve => { finishSave = resolve; });
  let failNext = true;
  const message = 'The operation could not be completed. Please try again.';
  try {
    await setOptions(page, { answer_legend: false });
    await page.goto(url('/settings'));
    const section = page.getByRole('region', { name: 'Options', exact: true });
    const legend = section.getByRole('switch', { name: legendLabel, exact: true });
    await expect(legend).not.toBeChecked();
    await page.route('**/api/settings/options/', async route => {
      if (route.request().method() !== 'PUT' || !failNext) return route.fallback();
      failNext = false;
      await held;
      await route.fulfill({ status: 500, json: { detail: message } });
    });
    await legend.click();
    await expect(legend).toBeDisabled();
    await expect(section.getByRole('switch', { name: 'Video materials', exact: true })).toBeEnabled();
    finishSave();
    await expect(section.getByRole('alert')).toHaveText(message);
    await expect(legend).toBeEnabled();
    await expect(legend).not.toBeChecked();
    for (const width of [360, 1440]) {
      await page.setViewportSize({ width, height: 900 });
      await expect(section.getByRole('alert')).toBeVisible();
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
      expect(await section.getByRole('alert').evaluate(node => node.scrollHeight <= node.clientHeight && node.scrollWidth <= node.clientWidth)).toBe(true);
    }
    await page.reload();
    await expect(legend).not.toBeChecked();
    await legend.click();
    await expect(legend).toBeChecked();
    await expect(section.getByRole('alert')).toHaveCount(0);
  } finally {
    finishSave();
    await page.unroute('**/api/settings/options/');
    await setOptions(page, { answer_legend: optionDefinitions.answer_legend.default });
    await page.reload();
  }
});

test('option answers that arrive out of order keep both changes', async ({ page }) => {
  await login(page);
  let deliver = () => {};
  const held = new Promise<void>(resolve => { deliver = resolve; });
  let holdNext = true;
  try {
    await setOptions(page, { answer_legend: false, review_notice: false });
    await page.goto(url('/settings'));
    const section = page.getByRole('region', { name: 'Options', exact: true });
    const legend = section.getByRole('switch', { name: legendLabel, exact: true });
    const notice = section.getByRole('switch', { name: optionDefinitions.review_notice.label, exact: true });
    await expect(legend).not.toBeChecked();
    await expect(notice).not.toBeChecked();
    await page.route('**/api/settings/options/', async route => {
      if (route.request().method() !== 'PUT' || !holdNext) return route.fallback();
      holdNext = false;
      // The server stores the first change now; its answer, without the second change, is delivered last.
      const response = await route.fetch();
      await held;
      await route.fulfill({ response });
    });
    await legend.click();
    await expect(legend).toBeDisabled();
    await notice.click();
    await expect(notice).toBeEnabled();
    await expect(notice).toBeChecked();
    deliver();
    await expect(legend).toBeEnabled();
    await expect(legend).toBeChecked();
    await expect(notice).toBeChecked();
    await page.reload();
    await expect(legend).toBeChecked();
    await expect(notice).toBeChecked();
  } finally {
    deliver();
    await page.unroute('**/api/settings/options/');
    const { answer_legend, review_notice } = optionDefaults();
    await setOptions(page, { answer_legend, review_notice });
    await page.reload();
  }
});
