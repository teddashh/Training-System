import { expect, test } from '@playwright/test';
import { login, post } from './exam-helpers';

const url = (path: string) => (process.env.E2E_SUBPATH || '') + path;

test('course grade visibility, section evidence and a spreadsheet report follow a real enrollment', async ({page, browser}) => {
  test.setTimeout(150_000);
  await login(page);
  const username = 'evidence-' + Date.now();
  const password = crypto.randomUUID() + 'Ab4!';
  const email = username + '@example.com';
  await post(page, 'users/', {username, email, password, display_name:'Course Participant', role:'learner'});
  const course = await post<{id:number}>(page, 'courses/', {
    title: username, published:true, blocks:[
      {type:'heading', text:'Opening check'}, {type:'text', text:'Prepare the equipment.'},
      {type:'heading', text:'Final check'}, {type:'text', text:'Record the outcome.'},
    ],
  });
  await page.goto(url('/authoring'));
  const open = async () => {
    await page.getByLabel('More actions for ' + username, {exact:true}).click();
    await page.getByRole('button', {name:'Progress and grades', exact:true}).click();
  };
  await open();
  const grades = page.getByRole('dialog', {name:'Progress and grades'});
  await grades.getByText('Grading policy', {exact:true}).click();
  await grades.getByLabel('Scale name').fill('Plant readiness');
  await grades.getByLabel('Show grades to participants').check();
  await grades.getByRole('button', {name:'Save grading policy'}).click();
  await expect(grades.getByText('Grading policy saved.')).toBeVisible();
  await grades.getByRole('button', {name:'Close', exact:true}).last().click();
  const learner = await browser.newPage({baseURL:new URL(page.url()).origin, viewport:{width:390, height:844}});
  try {
    await login(learner, email, password);
    await learner.goto(url(`/courses?course=${course.id}&action=learn`));
    await learner.getByRole('button', {name:'Complete section 1', exact:true}).click();
    await expect(learner.getByText('Section 1 completed', {exact:true})).toBeVisible();
    await learner.goto(url('/my-training'));
    await learner.getByRole('button', {name:'My course progress'}).click();
    const mine = learner.getByRole('dialog', {name:'My course progress'});
    await expect(mine.getByText('Plant readiness', {exact:true})).toBeVisible();
    await expect(mine.getByText('50%', {exact:true}).first()).toBeVisible();
    expect(await learner.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    await open();
    await expect(grades.getByText('Course Participant', {exact:true})).toBeVisible();
    const downloaded = page.waitForEvent('download');
    await grades.getByRole('link', {name:'Export grade CSV'}).click();
    const file = await downloaded;
    expect(file.suggestedFilename()).toBe(`course-${course.id}-grades.csv`);
    const {readFile} = await import('node:fs/promises');
    const csv = await readFile(await file.path(), 'utf8');
    expect(csv).toContain('Opening check');
    expect(csv).toContain('Course Participant');
  } finally {
    await learner.close();
  }
});
