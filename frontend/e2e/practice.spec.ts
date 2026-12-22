import { expect, test } from '@playwright/test';
import { login, post } from './exam-helpers';

const url = (path: string) => (process.env.E2E_SUBPATH || '') + path;

test('an author attaches a practice set and a learner checks, retries and resumes it on mobile', async ({page, browser}) => {
  test.setTimeout(180_000);
  await login(page);
  const id = Date.now();
  const email = 'practice-' + id + '@example.com';
  const password = crypto.randomUUID() + 'Aa5!';
  await post(page, 'users/', {username: 'practice-' + id, email, password, display_name: 'Practice learner', role:'learner'});
  const prompt = 'Practice station ' + id;
  const question = {type:'single', description:prompt, options:['Line lead', 'Customer'], solution:[0], points:10};
  await post(page, 'question-bank/', {...question, category:'Assembly', explanation:'Ask the shift lead.'});
  const title = 'Final paper ' + id;
  const exam = await post<{id:number}>(page, 'exams/', {
    title, published:true, questions:[{...question, description:'Official exam only'}],
  });
  await page.goto(url('/exams?exam=' + exam.id + '&action=edit'));
  const editor = page.getByRole('dialog', {name:'Edit exam', exact:true});
  await editor.getByLabel('Exam title', {exact:true}).waitFor({state:'visible', timeout:30000});
  const options = editor.locator('details.course-options');
  if (!await options.evaluate(el => el.hasAttribute('open'))) await options.locator('summary').click();
  await editor.getByRole('button', {name:'Select practice questions'}).click();
  await page.getByRole('checkbox', {name:new RegExp(prompt)}).check();
  await page.getByRole('button', {name:/Add selected questions/}).click();
  await editor.getByRole('button', {name:'Save exam'}).click();
  await expect(editor).toBeHidden({timeout:20000});
  const learner = await browser.newPage({baseURL:new URL(page.url()).origin, viewport:{width:390,height:844}});
  try {
    await login(learner, email, password);
    await learner.goto(url('/exams'));
    const open = learner.locator('article').filter({hasText:title}).getByRole('button', {name:'Practice', exact:true});
    await open.click();
    const dialog = learner.getByRole('dialog', {name:/Practice/});
    await expect(dialog).toContainText(prompt, {timeout:20000});
    await expect(dialog).not.toContainText('Official exam only');
    await expect(dialog).not.toContainText('Ask the shift lead.');
    await dialog.getByRole('radio', {name:/Customer/}).check();
    await dialog.getByRole('button', {name:'Check answer'}).click();
    await expect(dialog.getByRole('status')).toContainText('0 / 10');
    await expect(dialog).toContainText('Ask the shift lead.');
    await dialog.getByRole('button', {name:'Try again'}).click();
    await dialog.getByRole('radio', {name:/Line lead/}).check();
    await dialog.getByRole('button', {name:'Check answer'}).click();
    await expect(dialog.getByRole('status')).toContainText('10 / 10');
    await learner.reload();
    await open.click();
    await expect(dialog.getByRole('status')).toContainText('Checks 2', {timeout:20000});
    expect(await learner.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBeTruthy();
    const response = await learner.request.get(url('/api/exams/' + exam.id + '/'));
    expect((await response.json()).attempts_used).toBe(0);
  } finally { await learner.close(); }
});
