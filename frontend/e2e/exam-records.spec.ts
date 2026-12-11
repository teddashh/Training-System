import { test, expect, type Page } from '@playwright/test';
import type { Access } from '../src/types';
import { mkdir } from 'node:fs/promises';

const url = (path: string) => (process.env.E2E_SUBPATH || '') + path;
const access: Access = { courses: 'all', exams: 'all', results: 'all', assign: true, invitations: true, system_admin: true, people: true, scorm_upload: true, scorm_source: true };
const course = { id: 901, record_id: 'TRN-000901', current_version: 2, title: 'Synthetic safety training', description: 'Synthetic preview only.', category: 'Synthetic', cover: 'learning-skills', duration_minutes: 60, delivery_mode: 'scheduled', venue: 'onsite', requires_approval: false, published: true, release_at: null, sessions: [], assessments: [], server_time: '2026-12-03T12:00:00Z', enrollment: null, can_learn: false, can_manage: true, blocks: [], package: null, progress: null, enrolled_count: 0 };
const exams = Array.from({ length: 9 }, (_, i) => ({ id: i + 1, record_id: `EXAM-${String(i + 1).padStart(6, '0')}`, current_version: 2, title: `Synthetic safety exam ${i + 1}`, description: 'Synthetic instructions.', published: i > 0, can_manage: true, can_view_results: true, available_to_me: false, question_count: 2, courses: [901], course_links: [], audience: 'all', starts_at: null, ends_at: null, active_attempt_id: null, last_result: null, attempts_remaining: 2, effective_attempt_limit: 2, max_attempts: 2, attempts_used: 0, duration_minutes: 30, pass_score: 70, server_time: '2026-12-03T12:00:00Z' }));
const history = (kind: string) => ({ record_id: kind === 'courses' ? course.record_id : exams[0].record_id, current_version: 2, versions: [
  { number: 2, created_at: '2026-12-03T12:00:00Z', actor: 'Synthetic Manager', baseline: false, content_hash: 'metadata-hash-two' },
  { number: 1, created_at: '2026-12-01T12:00:00Z', actor: null, baseline: true, content_hash: 'metadata-hash-one' },
] });

async function mock(page: Page, overrides: { access?: Access; rows?: typeof exams; languages?: string[]; failExport?: boolean; as400?: boolean } = {}) {
  const requests: { path: string; method: string }[] = [], errors: string[] = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.route('**/api/**', route => {
    const request = route.request(), target = new URL(request.url()), path = target.pathname.replace(/^.*\/api\//, '');
    requests.push({ path: path + target.search, method: request.method() });
    if (path === 'exam-exports/') {
      if (overrides.failExport) return route.fulfill({ status: 403, json: { detail: 'You cannot export these exams.' } });
      const ibmi = target.searchParams.get('format') === 'ibmi';
      return route.fulfill({ body: ibmi ? 'Exam,Participant,Passed,Department,Exam ID,Employee ID,Employee e-mail\r\n' : 'record_id,title\nEXAM-000001,Synthetic safety exam\n', contentType: 'text/csv', headers: { 'Content-Disposition': `attachment; filename="synthetic-exams${ibmi ? '-passed-as400' : ''}.csv"` } });
    }
    const data = path === 'auth/session/' ? { user: { id: 901, username: 'synthetic-manager', display_name: 'Synthetic Manager', email: 'manager@example.test', role: 'admin', access: overrides.access || access, employment: 'employee', department: 'Synthetic', employee_id: null }, entra_enabled: false, demo_mode: false, languages: overrides.languages || ['en'], options: { as400_results: overrides.as400 ?? true } }
      : path === 'exams/' ? overrides.rows || exams
      // The editor reads the exam itself when it opens.
      : /^exams\/\d+\/$/.test(path) ? (overrides.rows || exams).find(row => row.id === Number(path.split('/')[1])) || {}
      : path === 'courses/' ? [course] : path === 'courses/901/' ? course
        : path === 'courses/901/training/' ? { id: 901, title: course.title, published: true, release_at: null, reminders: false, registration_url: null, sessions: [], quizzes: [], people: 0 }
          : path.endsWith('/versions/') ? { ...history(path.split('/')[0]), snapshot: { solution: 'NEVER DISPLAY HISTORICAL ANSWERS' } }
            : path === 'exams/audience-options/' ? { departments: [], people: [] } : [];
    return route.fulfill({ json: data });
  });
  return { requests, errors };
}

async function screenshot(page: Page, name: string, width: number) {
  if (!process.env.RECORDS_SCREENSHOT_DIR) return;
  await mkdir(process.env.RECORDS_SCREENSHOT_DIR, { recursive: true, mode: 0o700 });
  await page.screenshot({ path: `${process.env.RECORDS_SCREENSHOT_DIR}/after-${name}-${width}.png`, fullPage: true });
}

test('disabled AS400 exports download CSV without a format choice', async ({ page }) => {
  const observed = await mock(page, { as400: false });
  await page.goto(url('/exams'));
  await page.getByRole('button', { name: 'Export all exams', exact: true }).click();
  const dialog = page.getByRole('dialog');
  await expect(dialog.getByRole('combobox')).toHaveCount(0);
  await expect(dialog).not.toContainText('Passed only for AS/400');
  const download = page.waitForEvent('download');
  await dialog.getByRole('button', { name: 'Download', exact: true }).click();
  expect((await download).suggestedFilename()).toBe('synthetic-exams.csv');
  expect(observed.requests.filter(request => request.path.startsWith('exam-exports/'))).toEqual([
    { path: 'exam-exports/?format=csv', method: 'GET' },
  ]);
});

async function noOverflow(page: Page) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  expect(await page.locator('.modal').evaluateAll(elements => elements.every(element => element.scrollWidth <= element.clientWidth + 1))).toBe(true);
}

for (const width of [390, 768, 1440]) test(`exam export scopes and metadata history at ${width}px`, async ({ page }) => {
  await page.setViewportSize({ width, height: 900 });
  const observed = await mock(page);
  await page.goto(url('/exams'));
  await expect(page.locator('.exam-card')).toHaveCount(9);
  await expect(page.locator('.exam-card').first()).toContainText('EXAM-000001 · Version 2');
  await screenshot(page, 'exams', width);
  await noOverflow(page);
  await page.goto(url('/exams?course=901&view=library'));
  await page.getByLabel('Search exams').fill('EXAM-000001');
  await expect(page.locator('.exam-card')).toHaveCount(1);

  for (const single of [false, true]) for (const format of ['csv', 'ibmi']) {
    if (single) {
      await page.locator('.exam-card summary').click();
      await page.getByRole('button', { name: 'Export exam', exact: true }).click();
    } else await page.getByRole('button', { name: 'Export all exams', exact: true }).click();
    const dialog = page.getByRole('dialog');
    if (single) {
      await expect(dialog).toContainText('EXAM-000001');
      await expect(dialog).not.toContainText('Includes this exam only.');
    } else await expect(dialog).toContainText('Search and course filters do not apply.');
    await dialog.getByLabel('Export format').selectOption(format);
    if (format === 'ibmi') {
      await expect(dialog).toContainText('Latest passing result for each employee and exam.');
      await expect(dialog.getByRole('option')).toHaveCount(2);
      await expect(dialog.getByRole('option', { name: 'Passed only for AS/400', exact: true })).toHaveCount(1);
      await expect(dialog).not.toContainText('IBM i import package');
    }
    else {
      await expect(dialog).toContainText('Submitted results with exam and employee identifiers.');
      await expect(dialog).not.toContainText('exam catalog');
    }
    await noOverflow(page);
    if (format === 'ibmi') await screenshot(page, single ? 'export-single' : 'export-all', width);
    else await screenshot(page, single ? 'export-single-csv' : 'export-all-csv', width);
    const download = page.waitForEvent('download');
    await dialog.getByRole('button', { name: 'Download', exact: true }).click();
    expect((await download).suggestedFilename()).toBe(`synthetic-exams${format === 'ibmi' ? '-passed-as400' : ''}.csv`);
    await expect(dialog).toHaveCount(0);
    expect(observed.requests.filter(request => request.path.startsWith('exam-exports/')).at(-1)).toEqual({ path: `exam-exports/?format=${format}${single ? '&exam=1' : ''}`, method: 'GET' });
  }

  await page.locator('.exam-card summary').click();
  await page.getByRole('button', { name: 'Version history', exact: true }).click();
  const dialog = page.getByRole('dialog');
  await expect(dialog).toContainText('Initial version');
  await expect(dialog).toContainText('Author unknown');
  await expect(dialog.locator('.time-zone-row').first()).toContainText(/\([^)]+\)/);
  await expect(dialog).not.toContainText('System time');
  await expect(dialog).not.toContainText('NEVER DISPLAY HISTORICAL ANSWERS');
  await expect(dialog).not.toContainText('metadata-hash');
  await noOverflow(page);
  await screenshot(page, 'exam-history', width);
  await dialog.getByRole('button', { name: 'Close', exact: true }).last().click();
  await page.getByRole('button', { name: 'Edit Synthetic safety exam 1', exact: true }).click();
  await expect(page.getByRole('dialog')).toContainText('EXAM-000001 · Version 2');
  await page.keyboard.press('Escape');

  await page.goto(url('/authoring/901'));
  await expect(page.locator('main')).toContainText('TRN-000901 · Version 2');
  await screenshot(page, 'training', width);
  await noOverflow(page);
  await page.locator('.training-heading summary').click();
  await page.getByRole('button', { name: 'Version history', exact: true }).click();
  await expect(page.getByRole('dialog')).toContainText('TRN-000901 · Version 2');
  await noOverflow(page);
  await screenshot(page, 'training-history', width);
  expect([...new Set(observed.requests.filter(request => request.path.endsWith('/versions/')).map(request => request.path))]).toEqual(['exams/1/versions/', 'courses/901/versions/']);
  expect(observed.requests.every(request => request.method === 'GET')).toBe(true);
  expect(observed.errors).toEqual([]);
});

test('a menu choice still works where a press does not move focus (Safari on iPhone, iPad and Mac)', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  // Safari does not focus a button or a link that is pressed: the element that had focus loses it instead, unless an
  // ancestor can take it. Chromium focuses the control, so the rule is reproduced here.
  await page.addInitScript(() => {
    document.addEventListener('mousedown', event => {
      const control = event.target instanceof Element ? event.target.closest('button, a[href]') : null;
      if (!control) return;
      event.preventDefault();
      const holder = control.parentElement?.closest('[tabindex]');
      if (holder instanceof HTMLElement) holder.focus();
      else if (document.activeElement instanceof HTMLElement) document.activeElement.blur();
    }, true);
  });
  const observed = await mock(page);
  await page.goto(url('/exams?course=901&view=library'));
  await page.getByLabel('Search exams').fill('EXAM-000001');
  await expect(page.locator('.exam-card')).toHaveCount(1);
  const menu = page.locator('.exam-card details.action-menu'), more = menu.locator('summary');

  await more.click();
  await page.getByRole('button', { name: 'Export exam', exact: true }).click();
  const dialog = page.getByRole('dialog');
  await expect(dialog).toContainText('EXAM-000001');
  const download = page.waitForEvent('download');
  await dialog.getByRole('button', { name: 'Download', exact: true }).click();
  expect((await download).suggestedFilename()).toBe('synthetic-exams.csv');
  await expect(dialog).toHaveCount(0);
  expect(observed.requests.filter(request => request.path.startsWith('exam-exports/')).at(-1)).toEqual({ path: 'exam-exports/?format=csv&exam=1', method: 'GET' });

  // The menu still closes on an outside press and when focus moves to another control.
  await more.click();
  await expect(menu).toHaveAttribute('open', '');
  await page.locator('h1').first().click();
  await expect(menu).not.toHaveAttribute('open', '');
  await more.click();
  await expect(menu).toHaveAttribute('open', '');
  await page.getByLabel('Search exams').focus();
  await expect(menu).not.toHaveAttribute('open', '');
  expect(observed.errors).toEqual([]);
});

test('export visibility honors results access and per-exam results permission independently of management', async ({ page }) => {
  const rows = [exams[0], { ...exams[1], can_view_results: false }, { ...exams[2], can_manage: false }];
  await mock(page, { access: { ...access, results: 'own' }, rows });
  await page.goto(url('/exams'));
  await expect(page.locator('.exam-card')).toHaveCount(3);
  await page.locator('.exam-card').nth(1).locator('summary').click();
  await expect(page.getByRole('button', { name: 'Export exam', exact: true })).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Version history', exact: true })).toBeVisible();
  await page.keyboard.press('Escape');
  await page.locator('.exam-card').nth(2).locator('summary').click();
  await expect(page.getByRole('button', { name: 'Export exam', exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Version history', exact: true })).toHaveCount(0);
  await page.keyboard.press('Escape');
  await page.unroute('**/api/**');
  const observed = await mock(page, { access: { ...access, results: 'none' }, rows });
  await page.reload();
  await expect(page.locator('.exam-card')).toHaveCount(2);
  await expect(page.getByRole('button', { name: 'Export all exams', exact: true })).toHaveCount(0);
  await page.locator('.exam-card').first().locator('summary').click();
  await expect(page.getByRole('button', { name: 'Export exam', exact: true })).toHaveCount(0);
  expect(observed.requests.some(request => request.path.startsWith('exam-exports/'))).toBe(false);
});

test('learners receive no export or version history controls', async ({ page }) => {
  const learner: Access = { courses: 'none', exams: 'none', results: 'none', assign: false, invitations: false, system_admin: false, people: false, scorm_upload: false, scorm_source: false };
  const observed = await mock(page, { access: learner, rows: exams.map(exam => ({ ...exam, can_manage: false, can_view_results: false })) });
  await page.goto(url('/exams'));
  await expect(page.getByRole('button', { name: /Export (all exams|exam)|Version history/ })).toHaveCount(0);
  expect(observed.requests.some(request => request.path.includes('/versions/') || request.path.startsWith('exam-exports/'))).toBe(false);
});

test('failed downloads show the server error and retain a retryable choice', async ({ page }) => {
  await mock(page, { failExport: true });
  await page.goto(url('/exams'));
  await page.getByRole('button', { name: 'Export all exams', exact: true }).click();
  await page.getByRole('dialog').getByLabel('Export format').selectOption('ibmi');
  await page.getByRole('dialog').getByRole('button', { name: 'Download', exact: true }).click();
  await expect(page.getByRole('dialog')).toContainText('You cannot export these exams.');
  await expect(page.getByRole('dialog').getByLabel('Export format')).toHaveValue('ibmi');
  await expect(page.getByRole('dialog').getByRole('button', { name: 'Download', exact: true })).toBeEnabled();
});

test('training management can find a record ID and open its metadata history', async ({ page }) => {
  await mock(page);
  const rows = Array.from({ length: 9 }, (_, i) => ({ ...course, id: 901 + i, record_id: `TRN-${String(901 + i).padStart(6, '0')}`, title: `Synthetic training ${i + 1}` }));
  await page.route('**/api/courses/', route => route.fulfill({ json: rows }));
  await page.goto(url('/authoring'));
  await page.getByLabel('Search courses').fill('TRN-000901');
  await expect(page.locator('.training-row')).toHaveCount(1);
  await expect(page.locator('.training-row')).toContainText('TRN-000901 · Version 2');
  await page.locator('.training-row summary').click();
  await page.getByRole('button', { name: 'Version history', exact: true }).click();
  await expect(page.getByRole('dialog')).toContainText('TRN-000901 · Version 2');
});

for (const [locale, exportLabel, historyLabel, baseline] of [
  ['zh-TW', '匯出所有考試', '版本紀錄', '初始版本'],
  ['es', 'Exportar todos los exámenes', 'Historial de versiones', 'Versión inicial'],
]) test(`export and version history remain readable in ${locale}`, async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 900 });
  await page.addInitScript(value => localStorage.setItem('training-language', value), locale);
  await mock(page, { languages: ['en', 'zh-TW', 'es'] });
  await page.goto(url('/exams'));
  await page.getByRole('button', { name: exportLabel, exact: true }).click();
  await page.getByRole('dialog').locator('select').filter({ has: page.locator('option[value="ibmi"]') }).selectOption('ibmi');
  await noOverflow(page);
  await screenshot(page, `export-${locale}`, 390);
  await page.keyboard.press('Escape');
  await page.locator('.exam-card').first().locator('summary').click();
  await page.getByRole('button', { name: historyLabel, exact: true }).click();
  await expect(page.getByRole('dialog')).toContainText(baseline);
  await noOverflow(page);
  await screenshot(page, `history-${locale}`, 390);
});
