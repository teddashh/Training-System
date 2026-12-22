import { expect, test } from '@playwright/test';
import { login, post } from './exam-helpers';

const url = (path: string) => (process.env.E2E_SUBPATH || '') + path;

test('authors mix fixed questions and weighted pools and preview an actual draw', async ({page}) => {
  test.setTimeout(120_000);
  await login(page);
  const exam = await post<{id:number}>(page, 'exams/', {
    title: 'Draw ' + Date.now(), allow_skip:true,
    questions: ['Fixed','First A','First B','Second A','Second B'].map((description, position) => ({
      description, type:'single', options:['OK','Other'], solution:[0], points:10, position,
    })),
  });
  await page.goto(url(`/exams?exam=${exam.id}&action=edit`));
  const edit = page.getByRole('dialog', {name:'Edit exam'});
  const options = edit.locator('details.course-options');
  await expect(options).toBeVisible();
  if (await options.getAttribute('open') === null) await options.locator('summary').first().click();
  const add = edit.getByRole('button', {name:'Add question pool', exact:true});
  await expect(add).toBeVisible();
  for (const [i, name] of ['Safety','Maintenance'].entries()) {
    await add.click();
    await edit.getByLabel('Pool name', {exact:true}).nth(i).fill(name);
    await edit.getByLabel('Points per selected question', {exact:true}).nth(i).fill(String(i ? 50 : 40));
    for (const question of [2*i+2, 2*i+3])
      await edit.getByRole('combobox', {name:'Question ' + question + ' pool', exact:true}).selectOption({label:name});
  }
  await expect(edit.getByText('3 questions per attempt · 100 points')).toBeVisible();
  await edit.getByRole('button', {name:'Save exam', exact:true}).click();
  await expect(edit).toBeHidden();
  await page.goto(url(`/exams?exam=${exam.id}&action=preview`));
  const preview = page.getByRole('dialog');
  await expect(preview.getByText('3 questions per attempt · 100 points')).toBeVisible();
  const started = page.waitForResponse(response => response.request().method() === 'POST' &&
    response.url().endsWith(`/api/exams/${exam.id}/previews/`));
  await preview.getByRole('button', {name:'Start untimed test'}).click();
  const response = await started;
  expect(response.status()).toBe(201);
  const trial = await response.json();
  expect(trial.question_count).toBe(3);
  expect(trial.questions.map((q:{points:number}) => q.points)).toEqual([10,40,50]);
  await expect(page).toHaveURL(url('/preview/' + trial.id));
});
