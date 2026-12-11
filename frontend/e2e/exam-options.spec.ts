import { test, expect, type Page } from '@playwright/test';
import { login, post, setOptions, startInPlayer } from './exam-helpers';
import { optionDefaults } from '../src/options';

const url = (path: string) => (process.env.E2E_SUBPATH || '') + path;
const notice = 'Response review is disabled for this exam. Only your score is available.';
const questions = [
  {type: 'single', description: 'Select the reporting procedure', options: ['Notify the supervisor', 'Ignore the issue'], solution: [0], points: 50},
  {type: 'single', description: 'Select the pedestrian route', options: ['Marked walkway', 'Vehicle lane'], solution: [0], points: 50},
];

async function answer(page: Page, choice: RegExp) {
  const saved = page.waitForResponse(response => /\/api\/attempts\/[^/]+\/$/.test(response.url()) && response.request().method() === 'PATCH');
  await page.getByRole('radio', {name: choice, exact: true}).check();
  expect((await saved).ok()).toBe(true);
  await expect(page.getByRole('status')).toHaveText('Answers saved automatically');
}

async function submitMixedResponses(page: Page) {
  await answer(page, /Notify the supervisor$/);
  await page.getByRole('button', {name: 'Next question', exact: true}).click();
  await answer(page, /Vehicle lane$/);
  await page.getByRole('button', {name: 'Finish and submit', exact: true}).click();
  await page.getByRole('dialog', {name: 'Confirm submission', exact: true})
    .getByRole('button', {name: 'Confirm submission', exact: true}).click();
  await expect(page.getByRole('heading', {name: 'Assessment completed', exact: true})).toBeVisible();
}

test('participant display options control points, progress legend and review notices', async ({page, browser}) => {
  test.setTimeout(120000);
  await login(page);
  const username = `display-options-${Date.now()}`, password = 'Local-display-2026!';
  await post(page, 'users/', {username, email: `${username}@example.test`, password, role: 'learner'});
  const exam = await post<{id: number}>(page, 'exams/', {
    title: `Display settings assessment ${Date.now()}`, style: 'standard', audience: 'all', published: true,
    allow_response_review: false, shuffle_questions: false, shuffle_options: false, questions,
  });
  const context = await browser.newContext();
  try {
    const learner = await context.newPage();
    await login(learner, username, password);
    learner.on('dialog', dialog => void dialog.accept());
    await learner.goto(url(`/exams?exam=${exam.id}&action=start`));
    for (const enabled of [true, false]) {
      await setOptions(page, {review_notice: enabled});
      await learner.reload();
      const instructions = learner.getByRole('dialog', {name: 'Exam instructions', exact: true});
      await expect(instructions).toBeVisible();
      await expect(instructions.getByText(notice, {exact: true})).toHaveCount(enabled ? 1 : 0);
      if (enabled) await expect(instructions.getByText(notice, {exact: true})).toBeVisible();
    }
    await startInPlayer(learner, exam.id);
    for (const display of [
      {question_points: true, answer_legend: false},
      {question_points: false, answer_legend: true},
    ]) {
      await setOptions(page, display);
      await learner.reload();
      await expect(learner.locator('.question-paper-meta > span').first()).toHaveText(display.question_points ? 'Question 01 · 50 points' : 'Question 01');
      const legend = learner.locator('.question-navigation > p');
      await expect(legend).toHaveCount(display.answer_legend ? 1 : 0);
      if (display.answer_legend) {
        await expect(legend).toHaveText('Answered Unanswered ');
        await expect(legend.locator('.tiny-dot.blue')).toBeVisible();
        await expect(legend.locator('.tiny-dot.neutral')).toBeVisible();
      }
    }
    await submitMixedResponses(learner);
    for (const enabled of [true, false]) {
      await setOptions(page, {review_notice: enabled});
      await learner.reload();
      await expect(learner.getByRole('heading', {name: 'Assessment completed', exact: true})).toBeVisible();
      await expect(learner.getByText(notice, {exact: true})).toHaveCount(enabled ? 1 : 0);
      if (enabled) await expect(learner.getByText(notice, {exact: true})).toBeVisible();
      await expect(learner.locator('.response-review')).toHaveCount(0);
    }
  } finally {
    await context.close();
    const {question_points, answer_legend, review_notice} = optionDefaults();
    await setOptions(page, {question_points, answer_legend, review_notice});
    await page.reload();
  }
});

test('complete response review includes correct answers and updates the exam editor wording', async ({page, browser}) => {
  test.setTimeout(120000);
  await login(page);
  const username = `complete-review-${Date.now()}`, password = 'Local-review-2026!';
  await post(page, 'users/', {username, email: `${username}@example.test`, password, role: 'learner'});
  const exam = await post<{id: number}>(page, 'exams/', {
    title: `Review settings assessment ${Date.now()}`, style: 'standard', audience: 'all', published: true,
    allow_response_review: true, shuffle_questions: false, shuffle_options: false, questions,
  });
  const context = await browser.newContext();
  try {
    const learner = await context.newPage();
    await login(learner, username, password);
    await setOptions(page, {review_all_questions: false, review_notice: true});
    await startInPlayer(learner, exam.id);
    await submitMixedResponses(learner);
    for (const enabled of [false, true, false]) {
      await setOptions(page, {review_all_questions: enabled});
      await learner.reload();
      const heading = enabled ? 'Your responses and feedback' : 'Questions answered incorrectly';
      const review = learner.getByRole('region', {name: heading, exact: true});
      await expect(review.getByRole('heading', {name: heading, exact: true})).toBeVisible();
      await expect(review.locator('.response-item')).toHaveCount(enabled ? 2 : 1);
      const incorrect = review.locator('.response-item').filter({hasText: '2. Select the pedestrian route'});
      await expect(incorrect.getByText('Vehicle lane', {exact: true})).toBeVisible();
      await expect(incorrect.getByText('Incorrect', {exact: true})).toBeVisible();
      await expect(review.getByText('Marked walkway', {exact: true})).toHaveCount(0);
      await expect(review.getByText('Notify the supervisor', {exact: true})).toHaveCount(enabled ? 1 : 0);
      await expect(review.getByText('Correct', {exact: true})).toHaveCount(enabled ? 1 : 0);
      await expect(learner.getByText(notice, {exact: true})).toHaveCount(0);
      if (enabled) await expect(review.locator('.response-item').first()).toContainText('1. Select the reporting procedure');

      await page.goto(url(`/exams?exam=${exam.id}&action=edit`));
      const editor = page.getByRole('dialog', {name: 'Edit exam', exact: true});
      await editor.getByText('More options', {exact: true}).click();
      await expect(editor.getByRole('checkbox', {name: enabled ? 'Show answers after submission' : 'Show incorrect answers after submission', exact: true})).toBeChecked();
      await expect(editor.getByText(enabled
        ? 'Participants see their answers and whether each was correct. Correct answers are not shown.'
        : 'Participants see the questions they answered incorrectly. Correct answers are not shown.', {exact: true})).toBeVisible();
    }
  } finally {
    await context.close();
    const {review_all_questions, review_notice} = optionDefaults();
    await setOptions(page, {review_all_questions, review_notice});
    await page.reload();
  }
});
