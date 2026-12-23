import { expect, test, type Page } from '@playwright/test';
import { login } from './exam-helpers';
import { JSZip } from './studio-project';
import type { Course } from '../../vendor/scormly/src/types/course';

const base = process.env.E2E_SUBPATH || '';

async function savedProject(page: Page): Promise<Course> {
  const save = page.locator('[data-tour=save]').filter({ visible: true });
  await save.click();
  await expect(save).toHaveText('Saved locally', { timeout: 15_000 });
  return page.evaluate(async () => {
    const projects = await (await navigator.storage.getDirectory()).getDirectoryHandle('projects');
    const id = decodeURIComponent(location.hash.split('/').pop()!).slice('browser:'.length);
    const dir = await projects.getDirectoryHandle(id);
    const project = await dir.getFileHandle('project.json');
    return JSON.parse(await (await project.getFile()).text());
  });
}

test('Studio home opens the builder with help, editable lesson order and restored deletions', async ({ page }) => {
  test.setTimeout(120_000);
  await page.setViewportSize({ width: 1440, height: 900 });
  await login(page);
  await page.goto(base + '/studio/');
  await expect(page.getByRole('button', { name: 'Create content' })).toBeVisible();
  const zip = new JSZip();
  zip.file('project.json', JSON.stringify({
    id: 'site', title: 'Site induction', theme: 'company', settings: {},
    lessons: [{ id: 'review', title: 'Review', status: 'published', blocks: [] }],
  }));
  await page.locator('input[type=file][accept*=".zip"]').setInputFiles({
    name: 'induction.zip', mimeType: 'application/zip', buffer: await zip.generateAsync({ type: 'nodebuffer' }),
  });

  const help = page.getByRole('button', { name: 'Help', exact: true });
  await help.click();
  await page.getByRole('menuitem', { name: /What's new/ }).click();
  const dialog = page.getByRole('dialog');
  await expect(dialog.locator('section li').first()).toBeVisible();
  await page.keyboard.press('Escape');
  await help.click();
  await page.getByRole('menuitem', { name: 'Questions & answers' }).click();
  await dialog.getByText('How do comments work?', { exact: true }).click();
  await expect(dialog.locator('#faq-11 p')).toContainText('Comments');
  await page.keyboard.press('Escape');

  const sidebar = page.locator('[data-tour=lessons]');
  const rows = sidebar.locator('li > [role=button]');
  await sidebar.getByRole('button', { name: /Add lesson/ }).click();
  const editing = rows.getByRole('textbox');
  await editing.fill('Arrival');
  await editing.press('Enter');
  await rows.last().press('Alt+ArrowUp');
  await expect(rows.first()).toContainText('Arrival');
  await rows.first().press('F2');
  await editing.fill('Arrival briefing');
  await editing.press('Enter');
  await expect(rows.first()).toContainText('Arrival briefing');
  await rows.last().hover();
  await rows.last().getByRole('button', { name: 'Delete lesson' }).click();
  await expect(rows).toHaveCount(1);
  await page.getByRole('button', { name: 'Undo', exact: true }).filter({ visible: true }).first().click();
  await expect(rows).toHaveCount(2);
  const saved = await savedProject(page);
  expect(saved.lessons.map(({ title, status }) => [title, status])).toEqual([
    ['Arrival briefing', 'draft'], ['Review', 'published'],
  ]);
});

test('Theme, cover, image optimization and lesson styling survive saving and reopening a project', async ({ page }) => {
  test.setTimeout(120_000);
  await page.setViewportSize({ width: 1440, height: 900 });
  await login(page);
  await page.goto(base + '/studio/#/app');
  const zip = new JSZip();
  zip.file('project.json', JSON.stringify({
    id: 'policy', title: 'Opening checks', theme: 'company', settings: {},
    intro: { enabled: true, layout: 'cover', showOutline: true },
    lessons: [{ id: 'first', title: 'Inspect', status: 'published', blocks: [
      { id: 'notice', type: 'paragraph', data: { html: '<p>Read the operating log.</p>' }, settings: {} },
    ] }],
  }));
  await page.locator('input[type=file][accept*=".zip"]').setInputFiles({
    name: 'checks.zip', mimeType: 'application/zip', buffer: await zip.generateAsync({ type: 'nodebuffer' }),
  });
  const notice = page.locator('[data-block-id="notice"]');
  await notice.click();
  await notice.getByRole('button', { name: 'Block style' }).click();
  await page.getByRole('radio', { name: 'Theme tint' }).click();
  await page.keyboard.press('Escape');

  await page.locator('[data-tour=settings]').click();
  await page.getByRole('tab', { name: 'Appearance' }).click();
  const themes = page.getByRole('radiogroup', { name: 'Theme', exact: true });
  for (const name of ['rose', 'ocean', 'forest', 'sunset', 'mono', 'indigo', 'crimson', 'mint', 'grape', 'terminal', 'company', 'custom']) {
    const choice = themes.locator('label[data-theme="' + name + '"]');
    await choice.click();
    await expect(choice.getByRole('radio')).toBeChecked();
  }
  const hex = page.getByLabel('Hex color', { exact: true });
  await hex.fill('#2563eb');
  await hex.blur();
  const dialog = page.getByRole('dialog');
  await dialog.getByText('Extra wide', { exact: true }).click();
  await dialog.getByText('Editorial', { exact: true }).click();
  await dialog.locator('#settings-block-animation').selectOption('slide');
  await page.keyboard.press('Escape');

  await page.locator('[data-tour=lessons]').getByRole('button', { name: /Introduction/ }).click();
  const banner = await page.evaluate(() => {
    const canvas = document.createElement('canvas');
    canvas.width = 2400;
    canvas.height = 600;
    const ctx = canvas.getContext('2d')!;
    ctx.fillStyle = '#2563eb';
    ctx.fillRect(0, 0, 2400, 600);
    return canvas.toDataURL().split(',')[1];
  });
  await page.getByLabel('Add cover image').setInputFiles({
    name: 'banner.png', mimeType: 'image/png', buffer: Buffer.from(banner, 'base64'),
  });
  const cover = page.locator('.sc-intro img');
  await expect(cover).toHaveJSProperty('naturalWidth', 1920);
  await expect(cover).toHaveJSProperty('naturalHeight', 480);
  const saved = await savedProject(page);
  expect(saved.theme).toBe('custom');
  expect(saved.customTheme?.accent.toLowerCase()).toBe('#2563eb');
  expect(saved.settings).toMatchObject({ typography: 'editorial', contentWidth: 'full', blockAnimation: 'slide' });
  expect(saved.coverImage).toMatch(/^assets\//);
  expect(saved.lessons[0].blocks[0].settings.background).toBe('soft');

  await page.reload();
  await page.locator('[data-tour=lessons]').getByRole('button', { name: /Introduction/ }).click();
  await page.locator('[data-tour=preview]').click();
  const preview = page.locator('#scormly-preview-content');
  await expect(preview).toHaveClass(/typo-editorial/);
  await expect(preview).toHaveCSS('max-width', '1448px');
  await expect(preview.locator('img')).toHaveJSProperty('naturalWidth', 1920);
});

test('Pointer dragging reorders blocks and persists the exact dropped order', async ({ page }) => {
  test.setTimeout(90_000);
  await page.setViewportSize({ width: 1440, height: 900 });
  await login(page);
  await page.goto(base + '/studio/#/app');
  const zip = new JSZip();
  const blocks = ['Start', 'Check', 'Finish'].map(id => ({
    id, type: 'paragraph', settings: {}, data: { html: '<p>' + id + '</p>' },
  }));
  zip.file('project.json', JSON.stringify({
    id: 'handover', title: 'Hand over', theme: 'company', settings: {},
    lessons: [{ id: 'first', title: 'Procedure', status: 'published', blocks }],
  }));
  await page.locator('input[type=file][accept*=".zip"]').setInputFiles({
    name: 'handover.zip', mimeType: 'application/zip', buffer: await zip.generateAsync({ type: 'nodebuffer' }),
  });
  const handles = page.locator('[data-block-id]').getByRole('button', { name: 'Drag to reorder' });
  await expect(handles).toHaveCount(3, { timeout: 15_000 });
  await handles.first().hover();
  const target = (await handles.last().boundingBox())!;
  await page.mouse.down();
  await page.mouse.move(target.x + target.width / 2, target.y + target.height / 2, { steps: 14 });
  await page.mouse.up();
  const order = ['Check', 'Finish', 'Start'];
  await expect(page.locator('[data-block-id] [contenteditable=true]')).toHaveText(order);
  expect((await savedProject(page)).lessons[0].blocks.map(block => block.id)).toEqual(order);
  await page.reload();
  await expect(page.locator('[data-block-id] [contenteditable=true]')).toHaveText(order, { timeout: 15_000 });
});

test('Welcome help explains draft visibility and remembers seen releases before a project is open', async ({ page }) => {
  await login(page);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(base + '/studio/');
  await expect(page.getByRole('button', { name: 'Create content' })).toBeVisible();
  const releases = page.getByRole('button', { name: "What's new", exact: true });
  await expect(releases).toContainText('New');
  await releases.click();
  const dialog = page.getByRole('dialog');
  await expect(dialog.locator('section li').first()).toContainText('published lessons');
  await page.keyboard.press('Escape');
  await expect(releases).toBeFocused();
  await expect(releases).toHaveText("What's new");
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);

  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto(base + '/studio/#/app');
  await page.reload();
  await expect(releases).toHaveText("What's new");
  const faq = page.getByRole('button', { name: 'Questions & answers' });
  await faq.click();
  await dialog.getByText('How do I keep draft lessons out of a course?', { exact: true }).click();
  await expect(dialog.locator('#faq-13 p')).toContainText('Editable project backups keep all drafts');
  await page.keyboard.press('Escape');
  await expect(faq).toBeFocused();
  await expect(page.locator('a.studio-back')).toHaveAttribute('href', base + '/authoring');
});
