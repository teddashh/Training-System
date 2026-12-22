import { expect, test, type Page } from '@playwright/test';
import { login } from './exam-helpers';

const base = process.env.E2E_SUBPATH || '';

async function projects(page: Page) {
  await page.getByTitle('Content options', { exact: true }).filter({ visible: true }).click();
  await page.getByRole('menuitem', { name: /^Projects…/ }).click();
}

test('A damaged undo file cannot hide a valid folder project from Recent projects', async ({ page }) => {
  test.setTimeout(90_000);
  await page.setViewportSize({ width: 1440, height: 900 });
  // Substitute only the OS picker. Chromium provides the directory, files,
  // IndexedDB handle storage, permissions, and all reads and writes.
  await page.addInitScript(() => {
    Object.defineProperty(window, 'showDirectoryPicker', { value: async () =>
      (await navigator.storage.getDirectory()).getDirectoryHandle('Receiving', { create: true }) });
  });
  await login(page);
  await page.goto(base + '/studio/#/app');
  await page.getByText('Advanced options', { exact: true }).click();
  await page.getByRole('button', { name: 'Save in a folder' }).click();
  const title = page.getByLabel('Content title', { exact: true });
  await expect(title).toHaveValue('Receiving', { timeout: 15_000 });
  await title.fill('Receiving checklist');
  const save = page.locator('[data-tour=save]').filter({ visible: true });
  await save.click();
  await expect(save).toHaveText('Saved locally', { timeout: 15_000 });
  await projects(page);
  const recent = page.getByRole('button', { name: 'Receiving', exact: true });
  await expect(recent).toBeVisible();

  // Simulate an interrupted sidecar write without touching project.json.
  const persisted = await page.evaluate(async () => {
    const folder = await (await navigator.storage.getDirectory()).getDirectoryHandle('Receiving');
    const read = async (name: string) => (await (await folder.getFileHandle(name)).getFile()).text();
    const history = await folder.getFileHandle('.scormly-history.json');
    const pending = await history.createWritable();
    await pending.write('{"past":[');
    await pending.close();
    return { title: JSON.parse(await read('project.json')).title, guide: await read('AGENTS.md') };
  });
  expect(persisted.title).toBe('Receiving checklist');
  expect(persisted.guide).toContain('project.json');
  await recent.click();
  await expect(title).toHaveValue('Receiving checklist', { timeout: 10_000 });
  await expect(page.getByRole('button', { name: 'Undo', exact: true })).toBeDisabled();
  await title.fill('Confirmed checklist');
  await save.click();
  await expect(save).toHaveText('Saved locally');
  await projects(page);
  await page.getByRole('button', { name: 'Remove from list' }).click();
  await expect(recent).toHaveCount(0);
  await page.getByText('Advanced options', { exact: true }).click();
  await page.getByRole('button', { name: 'Open a folder' }).click();
  await expect(title).toHaveValue('Confirmed checklist', { timeout: 10_000 });
  await page.getByRole('button', { name: 'Undo', exact: true }).click();
  await expect(title).toHaveValue('Receiving checklist');
});
