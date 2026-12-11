import { test, expect, type Page } from '@playwright/test';
import { login, post, startInPlayer, leavePlayer } from './exam-helpers';
import { navigateArea } from './navigation';

const url = (path: string) => (process.env.E2E_SUBPATH || '') + path;
const standardRules = ['Starting a new exam counts toward your attempt limit.',
  'You may resume an exam in progress. The timer continues while you are away, and responses are submitted automatically when time expires.'];
const standardRule = standardRules[1];
const questions = [{type: 'single', description: 'Choose the safe action', options: ['Report the issue', 'Ignore the issue'], solution: [0], points: 100}];

async function answerAndSave(page: Page, answer = 'Report the issue') {
  const saving = page.waitForResponse(r => /\/api\/attempts\/[^/]+\/$/.test(r.url()) && r.request().method() === 'PATCH');
  await page.getByRole('radio', {name: new RegExp(`${answer}$`)}).check();
  expect((await saving).ok()).toBe(true);
  await expect(page.getByRole('status')).toHaveText('Answers saved automatically');
}

async function submit(page: Page, passed = true) {
  await page.getByRole('button', {name: 'Finish and submit', exact: true}).click();
  await page.getByRole('dialog', {name: 'Confirm submission', exact: true})
    .getByRole('button', {name: 'Confirm submission', exact: true}).click();
  await expect(page.getByRole('heading', {name: passed ? 'Congratulations, you passed' : 'Assessment completed', exact: true})).toBeVisible();
}

type Sitting = {
  id: string; number: number; style: 'internal' | 'standard'; run: string;
  deadline: string; answers: Record<string, unknown>;
};
type ExamState = {attempts_used: number; attempts_remaining: number; active_attempt_id: string | null};

async function read<T>(page: Page, path: string): Promise<T> {
  const response = await page.request.get(url(`/api/${path}`));
  expect(response.ok()).toBe(true);
  return response.json();
}

async function freshAccount(page: Page, prefix: string) {
  const username = `${prefix}-${Date.now()}`, password = 'Local-assessment-2026!';
  await post(page, 'users/', {username, email: `${username}@example.test`, password, role: 'learner'});
  return {username, password};
}

function examCard(page: Page, title: string) {
  return page.locator('.exam-card').filter({has: page.getByRole('heading', {name: title, exact: true})});
}

async function leaveStandard(page: Page) {
  await page.getByRole('button', {name: 'Leave', exact: true}).click();
  await expect(page).toHaveURL(url('/exams'));
  await expect(page.getByRole('heading', {name: 'Exams', exact: true})).toBeVisible();
  await expect(page.getByRole('dialog', {name: 'Exit without submitting?', exact: true})).toHaveCount(0);
}

async function resumeCard(page: Page, title: string, examId: number): Promise<Sitting> {
  await examCard(page, title).getByRole('link', {name: 'Resume', exact: true}).click();
  const response = page.waitForResponse(r => r.url().endsWith(`/exams/${examId}/start/`) && r.request().method() === 'POST');
  await page.getByRole('dialog', {name: 'Exam instructions', exact: true})
    .getByRole('button', {name: 'Resume', exact: true}).click();
  const started = await response;
  expect(started.ok()).toBe(true);
  await expect(page).toHaveURL(url(`/attempt/${(await started.json()).id}`));
  return started.json();
}

async function changeStyle(page: Page, examId: number, style: 'internal' | 'standard') {
  await page.goto(url(`/exams?exam=${examId}&action=edit`));
  const editor = page.getByRole('dialog', {name: 'Edit exam', exact: true});
  await editor.getByRole('combobox', {name: 'Exam style', exact: true}).selectOption(style);
  const updating = page.waitForResponse(r => r.url().endsWith(`/exams/${examId}/`) && r.request().method() === 'PATCH');
  await editor.getByRole('button', {name: 'Save exam', exact: true}).click();
  const saved = await updating;
  expect(saved.ok()).toBe(true);
  expect((await saved.json()).style).toBe(style);
  await expect(editor).toHaveCount(0);
}

async function noHorizontalScroll(page: Page) {
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
}

test('organizer persists the selected rule set through creation and editing', async ({page}) => {
  await login(page);
  await navigateArea(page, 'Exams');
  await page.getByRole('button', {name: 'New exam', exact: true}).click();
  const style = page.getByRole('combobox', {name: 'Exam style', exact: true});
  await expect(style).toHaveValue('internal');
  await expect(style.locator('option:checked')).toHaveText('Internal training exam');
  await expect(page.getByText('Only submitted exams count toward the attempt limit. Exiting, inactivity sign-out or expiry of the time limit requires a restart.', {exact: true})).toBeVisible();
  await style.selectOption('standard');
  await expect(page.getByText('Starting a new exam counts as an attempt. Participants may resume an exam in progress; the timer continues while they are away.', {exact: true})).toBeVisible();
  const title = `Configuration check ${Date.now()}`;
  await page.getByLabel('Exam title', {exact: true}).fill(title);
  await page.getByLabel('Question 1 content', {exact: true}).fill('Choose an action');
  await page.getByLabel('Question 1 option 1', {exact: true}).fill('Report');
  await page.getByLabel('Question 1 option 2', {exact: true}).fill('Ignore');
  const creating = page.waitForResponse(r => r.url().endsWith('/exams/') && r.request().method() === 'POST');
  await page.getByRole('button', {name: 'Save exam', exact: true}).click();
  const created = await creating;
  expect(created.ok(), await created.text()).toBe(true);
  const exam = await created.json();
  expect(exam.style).toBe('standard');
  await page.goto(url(`/exams?exam=${exam.id}&action=edit`));
  await expect(style).toHaveValue('standard');
  await page.reload();
  await expect(style).toHaveValue('standard');
  // Also exercise PATCH, then reload the edit form again.
  await page.getByLabel('Exam title', {exact: true}).fill(title + ' saved');
  const updating = page.waitForResponse(r => r.url().endsWith(`/exams/${exam.id}/`) && r.request().method() === 'PATCH');
  await page.getByRole('button', {name: 'Save exam', exact: true}).click();
  expect((await (await updating).json()).style).toBe('standard');
  await page.goto(url(`/exams?exam=${exam.id}&action=edit`));
  await expect(style).toHaveValue('standard');
});

test('account sitting resumes saved answers and stays signed in without activity', async ({page, browser}) => {
  test.setTimeout(120000);
  await login(page);
  const stamp = Date.now(), username = `style-person-${stamp}`, password = 'Local-style-2026!';
  await post(page, 'users/', {username, email: `${username}@example.test`, password, role: 'learner'});
  const exam = await post<{id: number}>(page, 'exams/', {
    title: `Continuing assessment ${stamp}`, style: 'standard', audience: 'all', published: true,
    duration_minutes: 30, max_attempts: 2, retry_interval_minutes: 0, shuffle_options: false, questions,
  });
  const context = await browser.newContext();
  try {
    const learner = await context.newPage();
    await login(learner, username, password);
    await learner.goto(url(`/exams?exam=${exam.id}&action=start`));
    await expect(learner.getByRole('dialog', {name: 'Exam instructions', exact: true}).getByText(standardRule, {exact: true})).toBeVisible();
    const started = await startInPlayer<{id: string; style: string; run: string}>(learner, exam.id);
    expect(started.style).toBe('standard');
    expect(started.run).toBe('');
    await answerAndSave(learner);
    // Accept only the existing browser reload warning; there is no in-app leave dialog.
    learner.on('dialog', dialog => void dialog.accept());
    await learner.reload();
    await expect(learner.getByRole('radio', {name: /Report the issue$/})).toBeChecked();
    await expect(learner.getByRole('heading', {name: 'You left before submitting', exact: true})).toHaveCount(0);
    await learner.getByRole('button', {name: 'Leave', exact: true}).click();
    await expect(learner).toHaveURL(url('/exams'));
    await expect(learner.getByRole('heading', {name: 'Exams', exact: true})).toBeVisible();
    await expect(learner.getByRole('dialog', {name: 'Exit without submitting?', exact: true})).toHaveCount(0);
    const card = learner.locator('.exam-card').filter({has: learner.getByRole('heading', {name: `Continuing assessment ${stamp}`, exact: true})});
    await expect(card.getByRole('link', {name: 'Resume', exact: true})).toBeVisible();
    const current = await (await learner.request.get(url(`/api/exams/${exam.id}/`))).json();
    expect(current.attempts_used).toBe(1);
    expect(current.active_attempt_id).toBe(started.id);
    await card.getByRole('link', {name: 'Resume', exact: true}).click();
    await expect(learner.getByRole('dialog', {name: 'Exam instructions', exact: true})
      .getByText('1 of 2 attempts used', {exact: true})).toBeVisible();
    await learner.getByRole('dialog', {name: 'Exam instructions', exact: true}).getByRole('button', {name: 'Resume', exact: true}).click();
    await expect(learner.getByRole('radio', {name: /Report the issue$/})).toBeChecked();
    await learner.clock.install();
    await learner.clock.runFor(4 * 60 * 1000);
    await expect(learner.getByText(/You will be signed out in \d+ seconds due to inactivity\./)).toHaveCount(0);
    await learner.clock.runFor(2 * 60 * 1000);
    await expect(learner.getByText(/You will be signed out in \d+ seconds due to inactivity\./)).toHaveCount(0);
    await expect(learner.getByLabel('Email, username or employee ID')).toHaveCount(0);
    await expect(learner.getByRole('button', {name: 'Leave', exact: true})).toBeVisible();
    await submit(learner);
    expect((await (await learner.request.get(url(`/api/exams/${exam.id}/`))).json()).attempts_used).toBe(1);
  } finally { await context.close(); }
});

test('personal invitation keeps one charge across reload and submission', async ({page, browser}) => {
  await login(page);
  const stamp = Date.now();
  const exam = await post<{id: number}>(page, 'exams/', {
    title: `Visitor assessment ${stamp}`, style: 'standard', audience: 'invitation', published: true,
    duration_minutes: 30, max_attempts: 2, retry_interval_minutes: 0, shuffle_options: false, questions,
  });
  const invitation = await post<{id: string; url: string}>(page, 'invitations/issue/', {
    exam: exam.id, key: `style-visitor-${stamp}@example.test`, max_attempts: 2, days: 1, require_email_verification: false,
  });
  const context = await browser.newContext();
  try {
    const guest = await context.newPage();
    guest.on('dialog', dialog => void dialog.accept());
    await guest.goto(invitation.url);
    await expect(guest.getByText(standardRule, {exact: true})).toBeVisible();
    await guest.getByRole('button', {name: 'Start exam', exact: true}).click();
    await answerAndSave(guest);
    expect((await (await page.request.get(url(`/api/invitations/${invitation.id}/`))).json()).used).toBe(1);
    await guest.reload();
    await expect(guest.getByRole('radio', {name: /Report the issue$/})).toBeChecked();
    await expect(guest.getByRole('heading', {name: 'You left before submitting', exact: true})).toHaveCount(0);
    await submit(guest);
    expect((await (await page.request.get(url(`/api/invitations/${invitation.id}/`))).json()).used).toBe(1);
  } finally { await context.close(); }
});

test('standard single-attempt budget permits Resume with a fixed deadline and live extension', async ({page, browser}) => {
  test.setTimeout(120000);
  await login(page);
  const account = await freshAccount(page, 'deadline-person');
  const title = `Deadline allowance ${Date.now()}`;
  const exam = await post<{id: number}>(page, 'exams/', {
    title, style: 'standard', audience: 'all', published: true, duration_minutes: 30,
    max_attempts: 1, retry_interval_minutes: 0, shuffle_options: false, questions,
  });
  const context = await browser.newContext();
  try {
    const learner = await context.newPage();
    await login(learner, account.username, account.password);
    const first = await startInPlayer<Sitting>(learner, exam.id);
    expect(first.style).toBe('standard');
    expect(first.run).toBe('');
    expect(first.deadline).toBeTruthy();
    expect(await read<ExamState>(learner, `exams/${exam.id}/`)).toMatchObject({
      attempts_used: 1, attempts_remaining: 0, active_attempt_id: first.id,
    });
    await answerAndSave(learner);
    await leaveStandard(learner);
    const card = examCard(learner, title);
    await expect(card.getByRole('link', {name: 'Resume', exact: true})).toBeVisible();
    await expect(card.getByRole('link', {name: /^(Start|Retake)$/})).toHaveCount(0);
    const resumed = await resumeCard(learner, title, exam.id);
    expect(resumed).toMatchObject({id: first.id, number: first.number, deadline: first.deadline});
    await expect(learner.getByRole('radio', {name: /Report the issue$/})).toBeChecked();

    const extension = await post<{previous_deadline: string; new_deadline: string}>(page, `attempts/${first.id}/extensions/`, {
      request_id: await page.evaluate(() => crypto.randomUUID()), minutes: 10, reason: 'Browser test live extension',
    });
    expect(extension.previous_deadline).toBe(first.deadline);
    expect(Date.parse(extension.new_deadline) - Date.parse(first.deadline)).toBe(10 * 60 * 1000);
    const timing = learner.waitForResponse(async r => {
      if (!r.url().endsWith(`/attempts/${first.id}/heartbeat/`) || !r.ok()) return false;
      return (await r.json()).deadline === extension.new_deadline;
    });
    // The same visibility sync used on returning to a tab; no reload or clock change.
    await learner.bringToFront();
    await learner.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));
    await timing;
    await expect(learner.locator('.exam-timer')).toContainText('Time remaining · +10 min', {timeout: 20000});
    await expect(learner.getByRole('radio', {name: /Report the issue$/})).toBeChecked();
    expect((await read<Sitting>(learner, `attempts/${first.id}/`)).deadline).toBe(extension.new_deadline);
    await submit(learner);
    expect(await read<ExamState>(learner, `exams/${exam.id}/`)).toMatchObject({
      attempts_used: 1, attempts_remaining: 0, active_attempt_id: null,
    });
    await learner.goto(url('/exams'));
    await expect(card.getByRole('link', {name: 'View results', exact: true})).toBeVisible();
    await expect(card.getByRole('link', {name: /^(Start|Resume|Retake)$/})).toHaveCount(0);
    // Direct preflight cannot bypass the exhausted budget either.
    await learner.goto(url(`/exams?exam=${exam.id}&action=start`));
    await expect(learner.getByRole('dialog', {name: 'Exam instructions', exact: true})
      .getByRole('button', {name: /^(Start exam|Retake|Resume)$/})).toBeDisabled();
  } finally { await context.close(); }
});

test('standard untimed expiry grades saved answers on the next attempt read without charging again', async ({page, browser}) => {
  test.setTimeout(120000);
  await login(page);
  const account = await freshAccount(page, 'expiry-person');
  const exam = await post<{id: number}>(page, 'exams/', {
    title: `Closing evidence ${Date.now()}`, style: 'standard', audience: 'all', published: true,
    duration_minutes: 0, ends_at: new Date(Date.now() + 24 * 60 * 60 * 1000).toISOString(),
    max_attempts: 1, retry_interval_minutes: 0, shuffle_options: false, questions,
  });
  const context = await browser.newContext();
  try {
    const learner = await context.newPage();
    await login(learner, account.username, account.password);
    const first = await startInPlayer<Sitting>(learner, exam.id);
    await answerAndSave(learner);
    const saved = await read<Sitting>(learner, `attempts/${first.id}/`);
    expect(Object.keys(saved.answers)).toHaveLength(1);
    await leaveStandard(learner);
    expect((await read<ExamState>(learner, `exams/${exam.id}/`)).attempts_used).toBe(1);
    // Editing an untimed exam moves its active deadline to the new closing time.
    await page.goto(url(`/exams?exam=${exam.id}&action=edit`));
    const editor = page.getByRole('dialog', {name: 'Edit exam', exact: true});
    const past = await page.evaluate(() => {
      const date = new Date(Date.now() - 5 * 60 * 1000);
      date.setMinutes(date.getMinutes() - date.getTimezoneOffset());
      return date.toISOString().slice(0, 16);
    });
    await editor.getByLabel('Closes at').fill(past);
    const updating = page.waitForResponse(r => r.url().endsWith(`/exams/${exam.id}/`) && r.request().method() === 'PATCH');
    await editor.getByRole('button', {name: 'Save exam', exact: true}).click();
    expect((await updating).ok()).toBe(true);
    await expect(editor).toHaveCount(0);

    // attempt_detail GET -> run_gate -> finalize_if_expired; no scheduler required.
    const reading = learner.waitForResponse(r => r.url().endsWith(`/attempts/${first.id}/`) && r.request().method() === 'GET');
    await learner.goto(url(`/attempt/${first.id}`));
    const completed = await (await reading).json();
    expect(completed).toMatchObject({id: first.id, style: 'standard', status: 'graded', score: 100, passed: true});
    expect(Date.parse(completed.deadline)).toBeLessThan(Date.parse(completed.server_time));
    await expect(learner.getByRole('heading', {name: 'Congratulations, you passed', exact: true})).toBeVisible();
    await expect(learner.locator('.result-score')).toContainText('100');
    expect(await read<ExamState>(learner, `exams/${exam.id}/`)).toMatchObject({attempts_used: 1, attempts_remaining: 0});
    // Re-reading a finalized sitting is also idempotent.
    expect((await read<{status: string}>(learner, `attempts/${first.id}/`)).status).toBe('graded');
    expect((await read<ExamState>(learner, `exams/${exam.id}/`)).attempts_used).toBe(1);
  } finally { await context.close(); }
});

test('form style changes convert a left internal sitting and preserve a running standard sitting', async ({page, browser}) => {
  test.setTimeout(180000);
  await login(page);
  const account = await freshAccount(page, 'conversion-person');
  const title = `Conversion policy ${Date.now()}`;
  const exam = await post<{id: number}>(page, 'exams/', {
    title, style: 'internal', audience: 'all', published: true, duration_minutes: 30,
    max_attempts: 2, retry_interval_minutes: 0, shuffle_options: false, questions,
  });
  const context = await browser.newContext();
  try {
    const learner = await context.newPage();
    await login(learner, account.username, account.password);
    const internal = await startInPlayer<Sitting>(learner, exam.id);
    expect(internal.style).toBe('internal');
    expect(internal.run).not.toBe('');
    await answerAndSave(learner);
    await leavePlayer(learner); // Requires the real "Exit without submitting?" confirmation.
    await expect(learner).toHaveURL(url('/exams'));
    expect((await read<ExamState>(learner, `exams/${exam.id}/`)).attempts_used).toBe(0);

    await changeStyle(page, exam.id, 'standard');
    const converted = await startInPlayer<Sitting>(learner, exam.id);
    expect(converted).toMatchObject({id: internal.id, number: internal.number, style: 'standard', run: '', answers: {}});
    await expect(learner.getByRole('radio', {name: /Report the issue$/})).not.toBeChecked();
    expect(await read<ExamState>(learner, `exams/${exam.id}/`)).toMatchObject({attempts_used: 1, attempts_remaining: 1});
    // A failed submission leaves the second start available; passing completes the exam.
    await answerAndSave(learner, 'Ignore the issue');
    await changeStyle(page, exam.id, 'internal');
    learner.on('dialog', dialog => void dialog.accept());
    await learner.reload();
    await expect(learner.getByRole('radio', {name: /Ignore the issue$/})).toBeChecked();
    await expect(learner.getByRole('heading', {name: 'You left before submitting', exact: true})).toHaveCount(0);
    expect((await read<Sitting>(learner, `attempts/${internal.id}/`)).style).toBe('standard');
    await leaveStandard(learner);
    const resumed = await resumeCard(learner, title, exam.id);
    expect(resumed).toMatchObject({id: internal.id, style: 'standard', run: ''});
    await expect(learner.getByRole('radio', {name: /Ignore the issue$/})).toBeChecked();
    await submit(learner, false);
    expect((await read<ExamState>(learner, `exams/${exam.id}/`)).attempts_used).toBe(1);
    const next = await startInPlayer<Sitting>(learner, exam.id);
    expect(next.id).not.toBe(internal.id);
    expect(next.number).toBe(internal.number + 1);
    expect(next.style).toBe('internal');
    expect(next.run).not.toBe('');
    expect(next.answers).toEqual({});
    expect((await read<ExamState>(learner, `exams/${exam.id}/`)).attempts_used).toBe(1);
    await leavePlayer(learner);
  } finally { await context.close(); }
});

test('standard general link verifies a fresh email and charges its personal invitation only once', async ({page, browser}) => {
  test.setTimeout(120000);
  test.skip(!process.env.TEST_EMAIL_DIR, 'Requires the test-only file email backend; enabled in CI.');
  const fs = await import('node:fs/promises');
  const path = await import('node:path');
  await login(page);
  const stamp = Date.now(), email = `standard-mailbox-${stamp}@example.com`;
  const exam = await post<{id: number}>(page, 'exams/', {
    title: `Mailbox verification ${stamp}`, style: 'standard', audience: 'invitation', published: true,
    duration_minutes: 30, max_attempts: 1, retry_interval_minutes: 0, shuffle_options: false, questions,
  });
  const general = await post<{id: string; url: string}>(page, 'general-invitations/', {exam: exam.id});
  const context = await browser.newContext();
  try {
    const guest = await context.newPage();
    await guest.goto(general.url);
    await expect(guest.getByRole('heading', {name: 'Enter your email to continue', exact: true})).toBeVisible();
    await guest.getByRole('textbox', {name: 'Email', exact: true}).fill(email);
    await guest.getByRole('button', {name: 'Send verification code', exact: true}).click();
    await expect(guest.getByRole('status')).toHaveText(`A verification code has been sent to ${email}.`);
    let code = '';
    await expect.poll(async () => {
      for (const file of await fs.readdir(process.env.TEST_EMAIL_DIR!)) {
        const message = await fs.readFile(path.join(process.env.TEST_EMAIL_DIR!, file), 'utf8');
        if (message.includes('To: ' + email)) code = message.match(/^Your verification code: (\d{6})\s*$/m)?.[1] || '';
      }
      return code.length;
    }).toBe(6);
    await guest.getByRole('textbox', {name: 'Six-digit verification code', exact: true}).fill(code);
    await guest.getByRole('button', {name: 'Verify and continue', exact: true}).click();
    await expect(guest.getByText('General invitation · No account required', {exact: true})).toBeVisible();
    await expect(guest.getByText(standardRule, {exact: true})).toBeVisible();
    const history = await read<{results: {id: string; general: string; used: number}[]}>(page, `invitations/?page=1&exam=${exam.id}`);
    expect(history.results).toHaveLength(1);
    const personal = history.results[0];
    expect(personal).toMatchObject({general: general.id, used: 0});
    const starting = guest.waitForResponse(r => r.url().endsWith('/guest/exam/') && r.request().method() === 'POST');
    await guest.getByRole('button', {name: 'Start exam', exact: true}).click();
    const sitting = await (await starting).json() as Sitting;
    expect(sitting).toMatchObject({style: 'standard', run: ''});
    expect((await read<{used: number}>(page, `invitations/${personal.id}/`)).used).toBe(1);
    await answerAndSave(guest);
    guest.on('dialog', dialog => void dialog.accept());
    await guest.reload();
    await expect(guest).toHaveURL(url(`/attempt/${sitting.id}?guest=1`));
    await expect(guest.getByRole('radio', {name: /Report the issue$/})).toBeChecked();
    await expect(guest.getByRole('heading', {name: 'You left before submitting', exact: true})).toHaveCount(0);
    expect((await read<{used: number}>(page, `invitations/${personal.id}/`)).used).toBe(1);
    await submit(guest);
    expect((await read<{used: number}>(page, `invitations/${personal.id}/`)).used).toBe(1);
  } finally { await context.close(); }
});

test('phone exam form, standard Resume and both Help rule lists fit at 390 pixels', async ({page, browser}) => {
  test.setTimeout(120000);
  await page.setViewportSize({width: 390, height: 844});
  await login(page);
  const account = await freshAccount(page, 'phone-person');
  const title = `Pocket assessment ${Date.now()}`;
  const exam = await post<{id: number}>(page, 'exams/', {
    title, style: 'standard', audience: 'all', published: true, duration_minutes: 30,
    max_attempts: 1, retry_interval_minutes: 0, shuffle_options: false, questions,
  });
  await page.goto(url(`/exams?exam=${exam.id}&action=edit`));
  const editor = page.getByRole('dialog', {name: 'Edit exam', exact: true});
  const style = editor.getByRole('combobox', {name: 'Exam style', exact: true});
  await expect(style).toBeVisible();
  await expect(style).toHaveValue('standard');
  await expect(style).toHaveAttribute('aria-describedby', 'exam-style-hint');
  await expect(editor.locator('#exam-style-hint')).toHaveText('Starting a new exam counts as an attempt. Participants may resume an exam in progress; the timer continues while they are away.');
  await expect(editor.locator('#exam-style-hint')).toBeVisible();
  await noHorizontalScroll(page);
  await editor.getByRole('button', {name: 'Cancel', exact: true}).click();

  const context = await browser.newContext({viewport: {width: 390, height: 844}});
  try {
    const learner = await context.newPage();
    await login(learner, account.username, account.password);
    await learner.goto(url(`/exams?exam=${exam.id}&action=start`));
    const preflight = learner.getByRole('dialog', {name: 'Exam instructions', exact: true});
    await expect(preflight.locator('ul.notice > li')).toHaveText(standardRules);
    await preflight.getByRole('button', {name: 'Cancel', exact: true}).click();
    const first = await startInPlayer<Sitting>(learner, exam.id);
    await answerAndSave(learner);
    await noHorizontalScroll(learner);
    await leaveStandard(learner);
    await expect(examCard(learner, title)).toBeVisible();
    await noHorizontalScroll(learner);
    expect((await resumeCard(learner, title, exam.id)).id).toBe(first.id);
    await expect(learner.getByRole('radio', {name: /Report the issue$/})).toBeChecked();
    await noHorizontalScroll(learner);
    await leaveStandard(learner);
    await learner.getByRole('button', {name: 'Open navigation', exact: true}).click();
    await learner.getByRole('button', {name: 'Help & support', exact: true}).click();
    const help = learner.getByRole('dialog').filter({has: learner.locator('.help-content')});
    const internalHeading = help.getByRole('heading', {name: 'Internal training exam', exact: true});
    const standardHeading = help.getByRole('heading', {name: 'Standard exam', exact: true});
    await expect(internalHeading).toBeVisible();
    await expect(internalHeading.locator('xpath=following-sibling::*[1][self::ul]').getByRole('listitem')).toHaveText([
      'If you exit the exam or the time limit expires, you must restart the exam.',
      'After 5 minutes of inactivity, you will be signed out and must restart the exam.',
      'Only submitted exams count toward your attempt limit.',
    ]);
    await expect(standardHeading).toBeVisible();
    await expect(standardHeading.locator('xpath=following-sibling::*[1][self::ul]').getByRole('listitem')).toHaveText(standardRules);
    await noHorizontalScroll(learner);
  } finally { await context.close(); }
});

test('standard retry wait blocks new starts while staff reopening preserves answers and usage', async ({page, browser}) => {
  test.setTimeout(120000);
  await login(page);
  const account = await freshAccount(page, 'reopening-person');
  const title = `Remediation window ${Date.now()}`;
  const exam = await post<{id: number}>(page, 'exams/', {
    title, style: 'standard', audience: 'all', published: true, duration_minutes: 30,
    max_attempts: 2, pass_score: 100, retry_interval_minutes: 60, shuffle_options: false, questions,
  });
  const context = await browser.newContext();
  try {
    const learner = await context.newPage();
    await login(learner, account.username, account.password);
    const first = await startInPlayer<Sitting>(learner, exam.id);
    const saving = learner.waitForResponse(r => r.url().endsWith(`/attempts/${first.id}/`) && r.request().method() === 'PATCH');
    await learner.getByRole('radio', {name: /Ignore the issue$/}).check();
    expect((await saving).ok()).toBe(true);
    await expect(learner.getByRole('status')).toHaveText('Answers saved automatically');
    await learner.getByRole('button', {name: 'Finish and submit', exact: true}).click();
    await learner.getByRole('dialog', {name: 'Confirm submission', exact: true})
      .getByRole('button', {name: 'Confirm submission', exact: true}).click();
    await expect(learner.getByRole('heading', {name: 'Assessment completed', exact: true})).toBeVisible();
    expect(await read<{status: string; score: number; passed: boolean}>(learner, `attempts/${first.id}/`))
      .toMatchObject({status: 'graded', score: 0, passed: false});
    await learner.goto(url('/exams'));
    const card = examCard(learner, title);
    await expect(card.locator('.retry-availability')).toContainText('You may try again at');
    await expect(card.locator('.retry-availability')).toContainText('Retry in');
    await expect(card.getByRole('link', {name: /^(Start|Resume|Retake)$/})).toHaveCount(0);
    expect(await read<ExamState>(learner, `exams/${exam.id}/`)).toMatchObject({attempts_used: 1, attempts_remaining: 1});
    // Inspection supplies the exact revision and submission timestamp required by ReopeningInput.
    const evidence = await read<{answer_revision: number; submitted_at: string; answers: Record<string, unknown>}>(page, `attempts/${first.id}/inspection/`);
    await post(page, `attempts/${first.id}/reopenings/`, {
      request_id: await page.evaluate(() => crypto.randomUUID()), minutes: 10, reason: 'Browser test correction window',
      answer_revision: evidence.answer_revision, submitted_at: evidence.submitted_at,
    });
    expect(await read<ExamState>(learner, `exams/${exam.id}/`)).toMatchObject({attempts_used: 1, attempts_remaining: 1, active_attempt_id: first.id});
    await learner.reload();
    const reopened = await resumeCard(learner, title, exam.id);
    expect(reopened).toMatchObject({id: first.id, number: first.number, style: 'standard', run: '', answers: evidence.answers});
    await expect(learner.getByRole('radio', {name: /Ignore the issue$/})).toBeChecked();
    await answerAndSave(learner);
    await submit(learner);
    expect(await read<ExamState>(learner, `exams/${exam.id}/`)).toMatchObject({attempts_used: 1, attempts_remaining: 1, active_attempt_id: null});
    expect(await read<{status: string; score: number; passed: boolean}>(learner, `attempts/${first.id}/`))
      .toMatchObject({status: 'graded', score: 100, passed: true});
  } finally { await context.close(); }
});

test('manager duplicates an exam from its phone menu and opens the draft editor',async({page})=>{
  await login(page);
  const source=await post<{id:number;title:string}>(page,'exams/',{title:`Synthetic copy exam ${Date.now()}`,published:true,style:'standard',questions});
  await page.setViewportSize({width:390,height:844});
  await page.goto(url('/exams'));
  // The search box is shown only for longer lists.
  await expect(page.locator('.exam-card').first()).toBeVisible();
  const search=page.getByRole('textbox',{name:'Search exams',exact:true});
  if(await search.count()) await search.fill(source.title);
  const card=page.locator('.exam-card').filter({hasText:source.title});
  await card.locator('summary').click();
  await card.getByRole('button',{name:'Duplicate',exact:true}).click();
  const dialog=page.getByRole('dialog',{name:'Duplicate',exact:true});
  await expect(dialog).toContainText('A draft copy will be created with the same questions and settings. Results and invitations are not copied.');
  expect(await dialog.evaluate(node=>node.scrollWidth<=node.clientWidth)).toBe(true);
  await dialog.getByRole('button',{name:'Duplicate',exact:true}).click();
  const editor=page.getByRole('dialog',{name:'Edit exam',exact:true});
  await expect(editor.getByLabel('Exam title',{exact:true})).toHaveValue('Copy of '+source.title);
  await expect(editor.getByLabel('Exam style',{exact:true})).toHaveValue('standard');
  await editor.getByRole('button',{name:'Close',exact:true}).click();
  await expect(page.locator('.exam-card').filter({hasText:'Copy of '+source.title}).getByText('Draft',{exact:true})).toBeVisible();
});
