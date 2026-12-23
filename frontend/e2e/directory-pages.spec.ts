import { expect, test } from '@playwright/test';
import { login, post } from './exam-helpers';

const base = process.env.E2E_SUBPATH || '';

test('people, learner and organizer course lists search outside the current page and keep direct links', async ({ page }) => {
  test.setTimeout(180_000);
  await login(page);
  await page.goto(base + '/people');
  const size = page.getByRole('combobox', { name: 'Items per page', exact: true });
  await size.selectOption('10', { timeout: 15_000 });
  const next = page.locator('.people-pagination').getByRole('button', { name: 'Next' });
  await next.click();
  await expect(page.locator('.people-pagination')).toContainText('Page 2 of');
  await page.getByRole('textbox', { name: 'Search people' }).fill('learner1@example.com');
  await expect(page.locator('.people-pagination')).toContainText('Page 1 of 1');
  await expect(page.locator('tbody tr')).toHaveCount(1);

  const prefix = 'Bridge workshop ' + Date.now();
  let firstId = 0;
  for (let i = 0; i < 11; i++) {
    const course = await post<{ id: number }>(page, 'courses/', {
      title: prefix + ' #' + i, category: 'Road crews', published: true, blocks: [],
    });
    if (i === 0) firstId = course.id;
  }
  for (const path of ['/authoring', '/courses']) {
    await page.goto(base + path);
    const search = page.getByRole('textbox', { name: 'Search courses' });
    await search.fill(prefix);
    await size.selectOption('10', { timeout: 15_000 });
    const rows = page.locator(path === '/authoring' ? '.training-row' : '.course-card');
    await expect(rows).toHaveCount(10);
    await next.click();
    await expect(rows).toHaveCount(1);
    await expect(rows).toContainText(prefix + ' #0');
    await search.fill(prefix + ' #8');
    await expect(rows).toContainText(prefix + ' #8');
    await expect(next).toHaveCount(0);
    await page.setViewportSize({ width: 390, height: 844 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
    await page.setViewportSize({ width: 1440, height: 900 });
  }
  await page.goto(base + '/authoring?course=' + firstId + '&action=edit');
  await expect(page.getByRole('dialog', { name: 'Course settings' })).toBeVisible({ timeout: 15_000 });
});

test('bank paging searches translated tags and keeps selected questions from different pages', async ({ page }) => {
  test.setTimeout(180_000);
  await login(page);
  const prefix = 'Inspection item ' + Date.now();
  const item = { type: 'single', options: ['Accept', 'Reject'], solution: [1], points: 5 };
  for (let i = 0; i < 11; i++) {
    await post(page, 'question-bank/', {
      ...item, description: prefix + ' #' + i, category: 'Workshop', tags: ['檢驗線' + i],
    });
  }
  await page.goto(base + '/question-bank');
  const search = page.getByRole('textbox', { name: 'Search question bank' });
  const size = page.getByRole('combobox', { name: 'Items per page', exact: true });
  const next = page.locator('.people-pagination').getByRole('button', { name: 'Next' });
  await search.fill(prefix);
  await size.selectOption('10', { timeout: 15_000 });
  await expect(page.locator('tbody tr')).toHaveCount(10);
  await next.click();
  await expect(page.locator('tbody tr')).toHaveCount(1);
  await expect(page.locator('tbody')).toContainText(prefix + ' #0');
  await page.getByRole('button', {name:'Import or export questions'}).click();
  const files = page.getByRole('dialog');
  await files.getByRole('button', {name:'Export questions'}).click();
  await files.getByLabel('File type').selectOption('yaml');
  await files.getByRole('button', {name:'Select this page'}).click();
  await expect(files).toContainText('1 of 200 selected');
  await files.getByRole('button', {name:'Previous', exact:true}).click();
  await files.getByRole('checkbox', {name:prefix + ' #8'}).check();
  await expect(files).toContainText('2 of 200 selected');
  const file = page.waitForEvent('download');
  await files.getByRole('button', {name:'Export selection'}).click();
  const yaml = await (await file).createReadStream();
  const chunks = [];
  for await (const chunk of yaml) chunks.push(chunk);
  const saved = Buffer.concat(chunks).toString();
  expect(saved).toContain(prefix + ' #0');
  expect(saved).toContain(prefix + ' #8');
  expect(saved).not.toContain(prefix + ' #9');
  await page.keyboard.press('Escape');
  await expect(files).toBeHidden();
  await search.fill('檢驗線7');
  await expect(page.locator('tbody')).toContainText(prefix + ' #7');
  await expect(next).toHaveCount(0);
  const exam = await post<{ id: number }>(page, 'exams/', {
    title: prefix, published: true, questions: [{ ...item, description: 'Official prompt' }],
  });
  await page.goto(base + '/exams?exam=' + exam.id + '&action=edit');
  const editor = page.getByRole('dialog', { name: 'Edit exam', exact: true });
  await editor.getByLabel('Exam title', { exact: true }).waitFor({ timeout: 30_000 });
  const options = editor.locator('details.course-options');
  if (!await options.evaluate(el => el.hasAttribute('open'))) await options.locator('summary').click();
  await editor.getByRole('button', { name: 'Select practice questions' }).click();
  await search.fill(prefix);
  await size.selectOption('10', { timeout: 15_000 });
  await expect(page.locator('.bank-picker-question')).toHaveCount(10);
  await page.getByRole('checkbox', { name: new RegExp(prefix + ' #9') }).check();
  await next.click();
  await page.getByRole('checkbox', { name: new RegExp(prefix + ' #0') }).check();
  await search.fill('檢驗線4');
  await expect(page.locator('.bank-picker-list')).toContainText(prefix + ' #4');
  await page.getByRole('button', { name: /Add selected questions.*2/ }).click();
  await expect(editor).toContainText(prefix + ' #9');
  await expect(editor).toContainText(prefix + ' #0');
});
