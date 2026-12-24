import { expect, test, type Page } from '@playwright/test';
import { csrfHeaders, login, post } from './exam-helpers';

const url = (path: string) => (process.env.E2E_SUBPATH || '') + path;
const question = 'The next shift has not acknowledged ticket 328. How do you hand over the open task?';
const courseText = 'Keep the ticket open. Record the new owner and wait for their acknowledgement before closing it.';

async function sitExam(page: Page, choice: number) {
  const instructions = page.getByRole('dialog', {name: 'Exam instructions', exact: true});
  await instructions.getByRole('button', {name: /^(Start exam|Retake)$/}).click();
  await expect(page.getByText(question, {exact: true})).toBeVisible();
  await page.locator('.answer-options input[type=radio]').nth(choice).check();
  await page.getByRole('button', {name: 'Finish and submit', exact: true}).click();
  await page.getByRole('button', {name: 'Confirm submission', exact: true}).click();
  const result = choice === 1 ? 'Congratulations, you passed' : 'Assessment completed';
  await expect(page.getByRole('heading', {name: result, exact: true})).toBeVisible();
  await expect(page.locator('.result-score')).toHaveText(choice === 1 ? '100 / 100' : '0 / 100');
}

test('a required exam unlocks after study and only a passing retake qualifies the learner', async ({page, browser}) => {
  test.setTimeout(180_000);
  await login(page);
  const stamp = Date.now();
  const username = 'handover-' + stamp;
  const password = crypto.randomUUID() + 'Ab4!';
  const email = username + '@example.com';
  const learnerAccount = await post<{id:number}>(page, 'users/', {username, email, password, display_name: 'Handover learner', role: 'learner'});
  const title = 'Shift handover ' + stamp;
  const course = await post<{id:number}>(page, 'courses/', {
    title, published: true, blocks: [{type: 'text', text: courseText}],
  });
  await post(page, 'assignments/', {
    kind: 'course', target_id: course.id, audience: 'people', people: [learnerAccount.id], notify: false,
  });
  const examTitle = 'Shift handover assessment ' + stamp;
  const bundle = {
    format: 'exam-bundle/1',
    exam: {title: examTitle, style: 'standard', audience: 'course', description: '', duration_minutes: 10,
      max_attempts: 2, pass_score: 80, allow_skip: true, allow_response_review: true,
      shuffle_questions: false, shuffle_options: false},
    questions: [{position: 0, type: 'single', description: question, points: 100, solution: [1],
      options: ['Close the ticket after sending a message.', 'Record the new owner and wait for acknowledgement.'],
      explanation: courseText}],
  };
  const edit = url(`/authoring?course=${course.id}&action=edit`);
  await page.goto(edit);
  const form = page.locator('.exam-import');
  await form.locator('summary').click();
  await form.locator('input[type=file]').setInputFiles({
    name: 'handover.exam.json', mimeType: 'application/json', buffer: Buffer.from(JSON.stringify(bundle)),
  });
  const optIn = form.getByRole('checkbox', {name: 'Require a passing exam for training completion'});
  await expect(optIn).not.toBeChecked();
  await optIn.check();
  await form.getByRole('button', {name: 'Import draft'}).click();
  const link = page.locator('.assessment-link').filter({hasText: examTitle});
  const gate = link.getByRole('checkbox', {name: 'Open this exam after course completion'});
  await expect(gate).toBeDisabled();
  await link.getByRole('button', {name: 'Make exam optional'}).click();
  await expect(gate).toBeEnabled();
  await expect(gate).toBeChecked();
  await link.getByRole('button', {name: 'Make exam required'}).click();
  await expect(link.getByText('Required exam', {exact: true})).toBeVisible();
  await page.reload();
  await expect(gate).toBeDisabled({timeout: 20_000});
  await link.getByRole('button', {name: 'Publish quiz', exact: true}).click();
  const publish = page.getByRole('dialog', {name: 'Publish quiz', exact: true});
  await expect(publish).toContainText('pass this exam to qualify');
  await publish.getByRole('button', {name: 'Publish quiz'}).click();
  await expect(link.getByText('Published', {exact: true})).toBeVisible();
  await expect(link.getByRole('button', {name: 'Make exam optional'})).toHaveCount(0);
  const path = url(`/api/courses/${course.id}/`);
  const {linked: [exam]} = await (await page.request.get(path + 'assessments/')).json();
  expect(exam).toMatchObject({published: true, release: 'required', audience: 'course'});

  const learner = await browser.newPage({baseURL: new URL(page.url()).origin, viewport: {width: 390, height: 844}});
  try {
    await login(learner, email, password);
    await learner.goto(url(`/courses?course=${course.id}&action=learn`));
    const lesson = learner.locator('.lesson-content');
    await expect(lesson).toContainText(courseText);
    await expect(lesson.locator('.required-exam')).toContainText('Complete the course to unlock');
    await expect(lesson.getByRole('link', {name: 'Take assessment'})).toHaveCount(0);
    const denied = await learner.request.post(url(`/api/exams/${exam.id}/start/`), {headers: await csrfHeaders(learner), data: {}});
    expect(denied.status()).toBe(404);
    const before = await (await learner.request.get(path)).json();
    expect(before.assessments).toMatchObject([{id: exam.id, available_to_me: false, has_passed: false}]);
    expect(JSON.stringify(before.assessments)).not.toContain(question);
    await lesson.getByRole('button', {name: 'Mark as completed'}).click();
    await lesson.getByRole('link', {name: 'Take assessment'}).click();
    await sitExam(learner, 0);
    await learner.getByRole('link', {name:'Review lesson', exact:true}).click();
    await expect(lesson).toContainText(courseText);
    await expect(lesson.locator('.required-exam')).toContainText('Retake required');
    await learner.goto(url('/my-training'));
    const card = learner.locator('.course-card').filter({hasText: title});
    await expect(card).toContainText('Course completed · exam required');
    await expect(card.locator('.required-exam')).toHaveText('Retake required');
    await card.getByRole('button', {name: 'My course progress'}).click();
    const report = learner.getByRole('dialog', {name: 'My course progress'});
    await expect(report.getByText('Retake required', {exact: true})).toBeVisible();
    const assigned = async () => (await learner.request.get(url('/api/assignments/'))).json();
    expect(await assigned()).toMatchObject([{
      target_id: course.id, progress: 100, qualification: 'retake', status: 'in_progress', completed_at: null,
    }]);
    await report.getByRole('button', {name: 'Close', exact: true}).last().click();
    await card.getByRole('link', {name: 'Retake', exact: true}).click();
    await sitExam(learner, 1);
    await expect(learner.getByRole('link', {name:'Review lesson', exact:true})).toHaveCount(0);
    await learner.goto(url('/my-training'));
    await expect(card).toContainText('Training completed');
    await expect(card.locator('.required-exam')).toHaveText('Required exam passed');
    await expect(card.getByRole('link', {name: 'Retake'})).toHaveCount(0);
    expect(await learner.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    await card.getByRole('button', {name: 'My course progress'}).click();
    await expect(report.getByText('Qualified', {exact: true})).toBeVisible();
    expect(await assigned()).toMatchObject([{
      target_id: course.id, qualification: 'qualified', status: 'completed', completed_at: expect.any(String),
    }]);
    await learner.goto(url('/assignments'));
    await expect(learner.getByRole('row').filter({hasText: title})).toContainText('Qualified');
    await page.goto(url('/authoring'));
    await expect(page.locator('.training-list')).toBeVisible();
    const search = page.getByLabel('Search courses', {exact: true});
    if (await search.isVisible()) await search.fill(title);
    await page.getByLabel('More actions for ' + title, {exact: true}).click();
    await page.getByRole('button', {name: 'Progress and grades', exact: true}).click();
    const manager = page.getByRole('dialog', {name: 'Progress and grades'});
    await expect(manager.getByText('Handover learner', {exact: true})).toBeVisible();
    await expect(manager.getByText('Qualified', {exact: true})).toBeVisible();
  } finally {
    await learner.close();
  }
});
