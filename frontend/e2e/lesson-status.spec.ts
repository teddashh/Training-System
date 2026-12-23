import { readFile } from 'node:fs/promises';
import { expect, test } from '@playwright/test';
import { login, post } from './exam-helpers';
import { JSZip } from './studio-project';

const base = process.env.E2E_SUBPATH || '';

test('Learner packages exclude draft lessons and assets while editable backups keep them', async ({ page }) => {
  test.setTimeout(180_000);
  await page.setViewportSize({ width: 1440, height: 900 });
  await login(page);
  const course = await post<{id: number}>(page, 'courses/', {
    title: 'Receiving ' + Date.now(), published: true, blocks: [],
  });
  await page.goto(base + '/studio/#/app');
  const project = new JSZip();
  project.file('project.json', JSON.stringify({
    id: 'site', title: 'Site induction', theme: 'company',
    settings: { contentLanguage: 'en' },
    units: [{ id: 'desk', title: 'Office' }, { id: 'lab', title: 'Draft unit' }],
    lessons: [
      { id: 'welcome', title: 'Welcome', status: 'draft', unitId: 'desk', blocks: [
        { id: 'body', type: 'paragraph', data: { html: '<p>Sign in at reception.</p>' }, settings: {} },
        { id: 'outline', type: 'courseOutline', data: { title: 'Other lessons', numbered: true }, settings: {} },
      ] },
      { id: 'work', title: 'Unfinished exercise', status: 'draft', unitId: 'lab', blocks: [
        { id: 'photo', type: 'image', data: { src: 'assets/images/draft.png', alt: '' }, settings: {} },
      ] },
    ],
  }));
  project.file('assets/images/draft.png', Buffer.from(
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==', 'base64'));
  await page.locator('input[type=file][accept*=".zip"]').setInputFiles({
    name: 'site.zip', mimeType: 'application/zip', buffer: await project.generateAsync({ type: 'nodebuffer' }),
  });

  const status = page.getByRole('combobox', { name: 'Lesson status', exact: true });
  const onlyPublished = page.getByRole('checkbox', { name: 'Only include published lessons in preview and exports' });
  await expect(status).toHaveValue('draft', { timeout: 15_000 });
  await expect(onlyPublished).not.toBeChecked();
  const preview = page.locator('#scormly-preview-content');
  await page.locator('[data-tour=preview]').click();
  await expect(preview).toContainText('Unfinished exercise');
  await page.keyboard.press('Escape');
  await onlyPublished.check();
  const packages = page.getByRole('button', { name: 'Export to SCORM' });
  await packages.click();
  await page.getByRole('menuitem', { name: 'SCORM 1.2' }).click();
  await expect(page.getByText('Mark at least one lesson as published.', { exact: true })).toBeVisible();

  await status.selectOption('published');
  const save = page.locator('[data-tour=save]').filter({ visible: true });
  await save.click();
  await expect(save).toHaveText('Saved locally');
  await page.reload();
  await expect(status).toHaveValue('published', { timeout: 15_000 });
  await expect(onlyPublished).toBeChecked();
  await page.locator('[data-tour=preview]').click();
  await expect(preview).toContainText('Sign in at reception.');
  await expect(preview).not.toContainText('Unfinished exercise');
  await page.keyboard.press('Escape');

  for (const format of ['SCORM 1.2', 'SCORM 2004', 'cmi5 (xAPI)']) {
    const downloading = page.waitForEvent('download', { timeout: 30_000 });
    await packages.click();
    await page.getByRole('menuitem', { name: format, exact: true }).click();
    const zip = await JSZip.loadAsync(await readFile(await (await downloading).path()));
    const payload = await zip.file('course-data.js')!.async('string');
    expect(payload).toContain('Sign in at reception.');
    expect(payload).not.toContain('Unfinished exercise');
    expect(payload).not.toContain('Draft unit');
    expect(zip.file('assets/images/draft.png')).toBeNull();
  }
  await page.getByRole('button', { name: 'Publish to course', exact: true }).filter({ visible: true }).click();
  await page.getByLabel('Course', { exact: true }).selectOption(String(course.id));
  const publish = page.waitForResponse(r => r.url().endsWith('/courses/' + course.id + '/upload/'));
  await page.getByRole('region', { name: 'Publish to course' }).getByRole('button', { name: 'Publish to course' }).click();
  expect((await publish).status()).toBe(201);
  const backup = await page.request.get(base + '/api/courses/' + course.id + '/source/');
  const zip = await JSZip.loadAsync(await backup.body());
  const source = JSON.parse(await zip.file('project.json')!.async('string'));
  expect(source.lessons.map((l: { status: string }) => l.status)).toEqual(['published', 'draft']);
  expect(source.settings.publishedLessonsOnly).toBe(true);
  expect(zip.file('assets/images/draft.png')).not.toBeNull();
});
