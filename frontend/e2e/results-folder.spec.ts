import { test, expect, type Page } from '@playwright/test';
import { csrfHeaders, login, post, setOptions } from './exam-helpers';
import type { Exam } from '../src/types';
import type { FolderRule, FolderSettings } from '../src/ResultsFolder';

const url = (path: string) => (process.env.E2E_SUBPATH || '') + path;
const account = 'EXAMPLE\\svc-training';
const password = 'Synthetic-folder-password-2026!';
const folder = '\\\\files.example.test\\Share\\Records';
const created = new WeakMap<Page, number[]>();
const panel = (page: Page) => page.getByRole('region', { name: 'Results folder', exact: true });
const dialog = (page: Page) => page.getByRole('dialog');

function settings(overrides: Partial<FolderSettings> = {}): FolderSettings {
  return { account, password_set: true, refused: false, rules: [], ...overrides };
}
function rule(exam: Exam, overrides: Partial<FolderRule> = {}): FolderRule {
  return { id: 901, exam: { id: exam.id, title: exam.title, record_id: exam.record_id }, folder,
    file_name: '', rows: 0, written_at: null, error: '', retry_at: null, ...overrides };
}
async function examFor(page: Page) {
  const exam = await post<Exam>(page, 'exams/', {
    title: `Synthetic results folder exam ${Date.now()}`, published: false,
    questions: [{ type: 'single', description: 'Choose the safe action', options: ['Report the issue', 'Ignore the issue'], solution: [0], points: 100 }],
  });
  created.set(page, [...(created.get(page) || []), exam.id]);
  return exam;
}
async function savedAccount(page: Page) {
  const response = await page.request.put(url('/api/results-folder/'), { headers: await csrfHeaders(page), data: { account, password } });
  expect(response.status()).toBe(200);
}
async function answered(page: Page, value: (read: number) => FolderSettings, status = 200) {
  const reads: number[] = [];
  await page.route('**/api/results-folder/', route => {
    if (route.request().method() !== 'GET') return route.fallback();
    reads.push(Date.now());
    return route.fulfill({ status, json: status === 200 ? value(reads.length) : { detail: 'Not found.' } });
  });
  return reads;
}
async function openSettings(page: Page) {
  // Let the lazy Settings screen mount on a running clock. Pause before its
  // first folder response can arm a timer, including StrictMode's initial reads.
  let paused: Promise<void> | undefined;
  await page.route('**/api/results-folder/', async route => {
    paused ??= page.clock.pauseAt(new Date('2026-12-10T12:00:01Z'));
    await paused;
    await route.fallback();
  });
  await page.goto(url('/settings'));
  await expect(page.getByRole('heading', { name: 'Settings', exact: true })).toBeVisible();
}
// The development server runs React StrictMode and mounts the page a second time once the session is confirmed, so
// the section may ask more than once while the page loads. Counts are compared with the number read once it is quiet.
async function loaded(page: Page, reads: number[]) {
  await page.waitForLoadState('networkidle');
  expect(reads.length).toBeGreaterThanOrEqual(1);
  return reads.length;
}
async function addExam(page: Page, exam: Exam, path = folder) {
  await panel(page).getByRole('button', { name: 'Add exam', exact: true }).click();
  await expect(dialog(page).getByRole('option', { name: `${exam.title} · ${exam.record_id}`, exact: true })).toHaveCount(1);
  // The label wraps the select, so its text includes the options: address the select itself.
  await dialog(page).locator('form select').selectOption(String(exam.id));
  await expect(dialog(page).getByLabel('Folder', { exact: true })).toHaveAttribute('maxlength', '400');
  await dialog(page).getByLabel('Folder', { exact: true }).fill(path);
  await dialog(page).getByRole('button', { name: 'Add', exact: true }).click();
}
async function noOverflow(page: Page) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  expect(await page.locator('.modal').evaluateAll(nodes => nodes.every(node => node.scrollWidth <= node.clientWidth + 1))).toBe(true);
}

test.beforeEach(async ({ page }) => {
  await page.clock.install({ time: new Date('2026-12-10T11:59:00Z') });
  await page.route('**/api/results-folder/test/', route => route.fulfill({ json: { ok: true } }));
  await login(page);
  await setOptions(page, { as400_results: true });
});
test.afterEach(async ({ page }) => {
  try {
    const exams = created.get(page) || [];
    if (!exams.length) return;
    // Only remove rules for this test's synthetic exams; never reach the file server.
    const response = await page.request.get(url('/api/results-folder/'));
    expect(response.ok()).toBe(true);
    const data: FolderSettings = await response.json();
    for (const row of data.rules.filter(row => exams.includes(row.exam.id))) {
      expect((await page.request.delete(url(`/api/results-folder/rules/${row.id}/`), { headers: await csrfHeaders(page) })).status()).toBe(204);
    }
  } finally {
    await setOptions(page, { as400_results: false });
    await page.reload();
  }
});

test('disabled AS400 option omits the Results folder and its requests', async ({ page }) => {
  await setOptions(page, { as400_results: false });
  let reads = 0;
  await page.route('**/api/results-folder/', route => { reads++; return route.fallback(); });
  await openSettings(page);
  await page.waitForLoadState('networkidle');
  await expect(panel(page)).toHaveCount(0);
  expect(reads).toBe(0);
});

test('configure the account, add an exam, and keep the password only in the request', async ({ page }) => {
  const exam = await examFor(page);
  // Also makes the empty state repeatable when this spec is run again on the same test database.
  const reads = await answered(page, () => settings({ account: '', password_set: false }));
  const tests: unknown[] = [];
  let finishTest!: () => void;
  const held = new Promise<void>(resolve => { finishTest = resolve; });
  await page.route('**/api/results-folder/test/', async route => {
    tests.push(route.request().postDataJSON());
    await held;
    await route.fulfill({ json: { ok: true } });
  });
  await openSettings(page);
  await expect(panel(page)).toContainText('Not configured');
  await loaded(page, reads);
  await expect(panel(page).getByRole('button', { name: 'Add exam', exact: true })).toBeDisabled();
  await expect(panel(page)).toContainText('Save an account first.');
  await panel(page).getByRole('button', { name: 'Change', exact: true }).click();
  await expect(dialog(page).getByLabel('Password', { exact: true })).toHaveAttribute('required', '');
  await expect(dialog(page).getByLabel('Account', { exact: true })).toHaveAttribute('maxlength', '200');
  await expect(dialog(page).getByLabel('Password', { exact: true })).toHaveAttribute('maxlength', '256');
  await dialog(page).getByLabel('Account', { exact: true }).fill(account);
  await dialog(page).getByLabel('Password', { exact: true }).fill(password);
  const saving = page.waitForResponse(response => response.url().endsWith('/api/results-folder/') && response.request().method() === 'PUT');
  await dialog(page).getByRole('button', { name: 'Save', exact: true }).click();
  const saved = await saving;
  expect(saved.status()).toBe(200);
  expect(saved.request().postDataJSON()).toEqual({ account, password });
  await expect(dialog(page)).toHaveCount(0);
  await expect(panel(page)).toContainText(account);
  await expect(panel(page)).toContainText('Password saved');
  expect(tests).toHaveLength(0);
  expect(await page.content()).not.toContain(password);
  expect(await page.evaluate(() => JSON.stringify([Object.entries(localStorage), Object.entries(sessionStorage)]))).not.toContain(password);
  await page.unroute('**/api/results-folder/');
  await addExam(page, exam);
  await expect(dialog(page)).toHaveCount(0);
  const row = panel(page).locator('.results-folder-rule').filter({ hasText: exam.title });
  await expect(row).toContainText('No export yet.');
  await expect(panel(page).getByRole('status')).toHaveText('Checking the folder…');
  expect(tests).toEqual([{ folder }]);
  finishTest();
  await expect(panel(page).getByRole('status')).toHaveText('Sign-in and folder confirmed.');

  await panel(page).getByRole('button', { name: 'Change', exact: true }).click();
  const secret = dialog(page).getByLabel('Password', { exact: true });
  await expect(secret).toHaveValue('');
  await expect(secret).toHaveAttribute('placeholder', 'Saved');
  await expect(secret).not.toHaveAttribute('required', '');
  const keeping = page.waitForResponse(response => response.url().endsWith('/api/results-folder/') && response.request().method() === 'PUT');
  await dialog(page).getByRole('button', { name: 'Save', exact: true }).click();
  expect((await keeping).request().postDataJSON()).toEqual({ account, password: '' });
  await expect(dialog(page)).toHaveCount(0);
  await expect(panel(page)).toContainText('Password saved');
  await expect.poll(() => tests.length).toBe(2);
  expect(tests[1]).toEqual({ folder });
  expect(await page.content()).not.toContain(password);
});

test('written rows use local time and retain their state until the next answer; errors take priority', async ({ page }) => {
  const exam = await examFor(page), written = rule(exam, { written_at: '2026-12-10T12:34:00Z', rows: 7, file_name: `exam-${exam.id}-passed-as400.csv` });
  let value = settings({ rules: [written] });
  const reads = await answered(page, () => value);
  await openSettings(page);
  const row = panel(page).locator('.results-folder-rule');
  const localTime = await page.evaluate(({ value }) => new Intl.DateTimeFormat('en', {
    year: 'numeric', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit',
  }).format(new Date(value)), { value: written.written_at! });
  await expect(row).toContainText(`Last export ${localTime}`);
  await expect(row).toContainText('· 7 passed');
  await expect(row).toContainText(written.file_name);
  const first = await loaded(page, reads);
  await page.clock.runFor(30_000);
  expect(reads).toHaveLength(first);
  value = settings({ rules: [{ ...written, error: 'The file could not be written.' }] });
  await page.reload();
  await expect(row.getByRole('alert')).toHaveText('The file could not be written.');
  await expect(row).not.toContainText('Last export');
  value = settings({ rules: [rule(exam, { error: 'The folder was not found.' })] });
  await page.reload();
  await expect(row.getByRole('alert')).toHaveText('The folder was not found.');
  await expect(row).not.toContainText('No export yet.');
});

test('refused sign-in replaces the password state; a missing password is required in Change', async ({ page }) => {
  let value = settings({ refused: true });
  await answered(page, () => value);
  await openSettings(page);
  await expect(panel(page).getByRole('alert')).toHaveText('The account or password was not accepted.');
  await expect(panel(page)).not.toContainText('Password saved');
  await expect(panel(page)).not.toContainText('Password required');
  value = settings({ password_set: false });
  await page.reload();
  await expect(panel(page)).toContainText('Password required');
  await panel(page).getByRole('button', { name: 'Change', exact: true }).click();
  await expect(dialog(page).getByLabel('Password', { exact: true })).toHaveValue('');
  await expect(dialog(page).getByLabel('Password', { exact: true })).toHaveAttribute('required', '');
  await expect(dialog(page).getByLabel('Password', { exact: true })).not.toHaveAttribute('placeholder', 'Saved');
});

test('test refusals are visible; export again keeps the old file until polling; Remove offers the exam again', async ({ page }) => {
  const exam = await examFor(page);
  await savedAccount(page);
  const persisted = await post<FolderRule>(page, 'results-folder/rules/', { exam: exam.id, folder });
  const written = { ...persisted, written_at: '2026-12-10T12:34:00Z', rows: 7, file_name: `exam-${exam.id}-passed-as400.csv` };
  let value = settings({ rules: [written] });
  await answered(page, () => value);
  const tested: unknown[] = [];
  await page.route('**/api/results-folder/test/', route => {
    tested.push(route.request().postDataJSON());
    return route.fulfill({ status: 400, json: { detail: 'The account cannot write to this folder.' } });
  });
  await openSettings(page);
  await panel(page).getByRole('button', { name: 'Change', exact: true }).click();
  await dialog(page).getByRole('button', { name: 'Save', exact: true }).click();
  await expect(panel(page).getByRole('alert')).toHaveText('The account cannot write to this folder.');
  expect(tested).toHaveLength(1);
  // PUT returns the real state; reload the answered written state for the write-again check.
  await page.reload();
  const row = panel(page).locator('.results-folder-rule');
  await expect(row).toContainText('· 7 passed');
  const writing = page.waitForResponse(response => response.url().endsWith(`/rules/${persisted.id}/write/`));
  await row.getByRole('button', { name: 'Export again', exact: true }).click();
  expect((await writing).status()).toBe(202);
  await expect(row).toContainText('· 7 passed');
  value = settings({ rules: [{ ...written, rows: 8, written_at: '2026-12-10T12:35:00Z' }] });
  await page.clock.runFor(10_000);
  await expect(row).toContainText('· 8 passed');
  const removing = page.waitForResponse(response => response.url().endsWith(`/rules/${persisted.id}/`) && response.request().method() === 'DELETE');
  await row.getByRole('button', { name: 'Remove', exact: true }).click();
  expect((await removing).status()).toBe(204);
  await expect(row).toHaveCount(0);
  await expect(dialog(page)).toHaveCount(0);
  value = settings();
  await panel(page).getByRole('button', { name: 'Add exam', exact: true }).click();
  await expect(dialog(page).getByRole('option', { name: `${exam.title} · ${exam.record_id}`, exact: true })).toHaveCount(1);
});

test('the server refuses a local folder in the dialog and creates no row', async ({ page }) => {
  const exam = await examFor(page);
  await savedAccount(page);
  await openSettings(page);
  await addExam(page, exam, 'C:\\Records');
  await expect(dialog(page).getByRole('alert')).toHaveText('Enter a folder such as \\\\server\\share\\folder.');
  await expect(dialog(page).getByLabel('Folder', { exact: true })).toHaveValue('C:\\Records');
  await expect(panel(page).locator('.results-folder-rule').filter({ hasText: exam.title })).toHaveCount(0);
});

test('a refused save clears the password and keeps the server sentence in the dialog', async ({ page }) => {
  await answered(page, () => settings());
  await page.route('**/api/results-folder/', route => route.request().method() === 'PUT'
    ? route.fulfill({ status: 400, json: ['Enter the password again.'] }) : route.fallback());
  await openSettings(page);
  await panel(page).getByRole('button', { name: 'Change', exact: true }).click();
  await dialog(page).getByLabel('Password', { exact: true }).fill(password);
  await dialog(page).getByRole('button', { name: 'Save', exact: true }).click();
  await expect(dialog(page).getByRole('alert')).toHaveText('Enter the password again.');
  await expect(dialog(page).getByLabel('Password', { exact: true })).toHaveValue('');
  expect(await page.content()).not.toContain(password);
  expect(await page.evaluate(() => JSON.stringify([Object.entries(localStorage), Object.entries(sessionStorage)]))).not.toContain(password);
});

for (const status of [403, 404, 500]) test(`a ${status} GET leaves no section or error`, async ({ page }) => {
  const reads = await answered(page, () => settings(), status);
  await openSettings(page);
  const first = await loaded(page, reads);
  await expect(panel(page)).toHaveCount(0);
  await expect(page.getByRole('heading', { name: 'Results folder', exact: true })).toHaveCount(0);
  await expect(page.getByRole('alert')).toHaveCount(0);
  await page.clock.runFor(130_000);
  expect(reads).toHaveLength(first);
});

test('an unanswered GET leaves no section or error', async ({ page }) => {
  await page.route('**/api/results-folder/', route => route.abort('failed'));
  const failed = page.waitForEvent('requestfailed', request => request.url().endsWith('/api/results-folder/'));
  await openSettings(page);
  await failed;
  await expect(panel(page)).toHaveCount(0);
  await expect(page.getByRole('alert')).toHaveCount(0);
});

test('a manager without system administration sees no Results folder', async ({ page }) => {
  const username = `synthetic-folder-manager-${Date.now()}`;
  await post(page, 'users/', { username, email: `${username}@example.test`, password, role: 'training_admin' });
  const logout = await page.request.post(url('/api/auth/logout/'), { headers: await csrfHeaders(page) });
  expect(logout.ok()).toBe(true);
  try {
    await login(page, username, password);
    let reads = 0;
    await page.route('**/api/results-folder/', route => { reads++; return route.fallback(); });
    await page.goto(url('/settings'));
    await expect(page.getByRole('heading', { name: 'This page does not exist or is not accessible', exact: true })).toBeVisible();
    await expect(page.getByRole('heading', { name: 'Results folder', exact: true })).toHaveCount(0);
    expect(reads).toBe(0);
  } finally {
    expect((await page.request.post(url('/api/auth/logout/'), { headers: await csrfHeaders(page) })).ok()).toBe(true);
    await login(page);
  }
});

// A request reaching the mock does not mean the browser has processed its response.
// Wait for each response to render before advancing the clock past another timer.
async function openPollingSettings(page: Page, rules: FolderRule[] = []) {
  let polling = false;
  const marker = (read: number) => `poll-response-${read}`;
  const reads = await answered(page, read => settings({ rules, account: polling ? marker(read) : account }));
  await openSettings(page);
  await expect(panel(page)).toContainText(rules.length ? 'No export yet.' : 'Password saved');
  const first = await loaded(page, reads);
  polling = true;
  async function expectPoll(number: number) {
    await expect(panel(page).getByText(marker(first + number), { exact: true })).toBeVisible();
    expect(reads).toHaveLength(first + number);
  }
  return { reads, first, expectPoll };
}

test('pending rows poll every ten seconds, stop after two minutes, and stop when leaving Settings', async ({ page }) => {
  const exam = await examFor(page);
  const { reads, first, expectPoll } = await openPollingSettings(page, [rule(exam)]);
  await page.clock.runFor(9_999);
  expect(reads).toHaveLength(first);
  await page.clock.runFor(1);
  await expectPoll(1);
  for (let i = 0; i < 11; i++) {
    await page.clock.runFor(10_000);
    await expectPoll(i + 2);
  }
  await page.clock.runFor(30_000);
  expect(reads).toHaveLength(first + 12);
  await page.reload();
  await expect(panel(page)).toContainText('No export yet.');
  const again = await loaded(page, reads);
  expect(again).toBeGreaterThan(first + 12);
  await panel(page).getByRole('button', { name: 'Change', exact: true }).click();
  await dialog(page).getByRole('button', { name: 'Cancel', exact: true }).click();
  await page.getByRole('button', { name: 'Management center', exact: true }).click();
  // While the next page is still loading, React keeps this one mounted out of sight: wait until it is replaced.
  await expect(page.getByRole('heading', { name: 'Management center', exact: true })).toBeVisible();
  await expect(panel(page)).toHaveCount(0);
  await page.clock.runFor(30_000);
  expect(reads).toHaveLength(again);
});

test('initial polling stops once a row has a time or an error; Add exam disappears when all exams have rules', async ({ page }) => {
  const exam = await examFor(page);
  let value = settings({ rules: [rule(exam)] });
  const reads = await answered(page, () => value);
  await openSettings(page);
  await expect(panel(page)).toContainText('No export yet.');
  const first = await loaded(page, reads);
  value = settings({ rules: [rule(exam, { error: 'The folder was not found.' })] });
  await page.clock.runFor(10_000);
  await expect(panel(page).getByRole('alert')).toHaveText('The folder was not found.');
  await page.clock.runFor(30_000);
  expect(reads).toHaveLength(first + 1);
  const exams: Exam[] = await (await page.request.get(url('/api/exams/'))).json();
  value = settings({ rules: exams.map((row, i) => rule(row, { id: i + 1, error: 'The folder was not found.' })) });
  await page.reload();
  await expect(panel(page).locator('.results-folder-rule')).toHaveCount(exams.length);
  await expect(panel(page).getByRole('button', { name: 'Add exam', exact: true })).toHaveCount(0);
});

test('an account change polls for two minutes even with no rows', async ({ page }) => {
  await savedAccount(page);
  const { reads, first, expectPoll } = await openPollingSettings(page);
  await page.clock.runFor(30_000);
  expect(reads).toHaveLength(first);
  await panel(page).getByRole('button', { name: 'Change', exact: true }).click();
  await dialog(page).getByRole('button', { name: 'Save', exact: true }).click();
  await expect(dialog(page)).toHaveCount(0);
  for (let i = 0; i < 12; i++) {
    await page.clock.runFor(10_000);
    await expectPoll(i + 1);
  }
  await page.clock.runFor(30_000);
  expect(reads).toHaveLength(first + 12);
});

test('390 px wraps a long folder and both dialogs fit', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const exam = await examFor(page), longFolder = folder + '\\A-long-folder-name-for-the-narrow-screen';
  await examFor(page);
  await answered(page, () => settings({ rules: [rule(exam, { folder: longFolder, written_at: '2026-12-10T12:34:00Z', rows: 17, file_name: `exam-${exam.id}-passed-as400-20261210-123400.csv` })] }));
  await openSettings(page);
  await expect(panel(page)).toContainText(longFolder);
  await noOverflow(page);
  await panel(page).getByRole('button', { name: 'Change', exact: true }).click();
  await noOverflow(page);
  await dialog(page).getByRole('button', { name: 'Cancel', exact: true }).click();
  await panel(page).getByRole('button', { name: 'Add exam', exact: true }).click();
  await dialog(page).getByLabel('Folder', { exact: true }).fill(longFolder);
  await noOverflow(page);
});


test('hidden Results folder polling resumes within its original deadline', async ({page}) => {
  const exam = await examFor(page);
  const { reads, first, expectPoll } = await openPollingSettings(page, [rule(exam)]);
  const visibility = (hidden: boolean) => page.evaluate(value => {
    Object.defineProperty(document, 'hidden', {configurable: true, value});
    document.dispatchEvent(new Event('visibilitychange'));
  }, hidden);
  try {
    await visibility(true);
    await page.clock.runFor(30_000);
    expect(reads).toHaveLength(first);
    await visibility(false);
    await expectPoll(1);
    await page.clock.runFor(10_000);
    await expectPoll(2);
    await visibility(true);
    await page.clock.runFor(90_000);
    expect(reads).toHaveLength(first + 2);
    await visibility(false);
    await page.clock.runFor(30_000);
    expect(reads).toHaveLength(first + 2);
  } finally {
    await page.evaluate(() => {
      Reflect.deleteProperty(document, 'hidden');
      document.dispatchEvent(new Event('visibilitychange'));
    });
  }
});
