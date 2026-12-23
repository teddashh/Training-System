import {expect,test} from '@playwright/test';
import {login, post} from './exam-helpers';
import {examAction} from './navigation';

test('staff can preview and apply a corrected frozen question in the monitor', async ({page}) => {
  test.setTimeout(120_000);
  await login(page);
  const title = 'Regrade ' + Date.now();
  const exam = await post<{id:number}>(page, 'exams/', {title, published:true,
    questions:[{description:'Correct a key',type:'single',points:10,options:['Report','Ignore'],solution:[1]}]});
  const active = await post<{id:string;questions:{id:number}[]}>(page,'exams/' + exam.id + '/start/',{});
  const original = await post<{score:number}>(page,'attempts/' + active.id + '/', {answers:{[active.questions[0].id]:0}});
  expect(original.score).toBe(0);
  await page.goto((process.env.E2E_SUBPATH || '') + '/exams');
  await examAction(page, title, 'Live exam monitor');
  const monitor = page.getByRole('dialog', {name:'Live exam monitor', exact:true});
  await monitor.getByRole('button',{name:'Regrade submission',exact:true}).click();
  const dialog = page.getByRole('dialog',{name:'Regrade submissions',exact:true});
  await dialog.getByLabel('Regrade scope').selectOption('learner');
  const question = dialog.getByLabel('Frozen question');
  await expect(question.locator('option')).toHaveCount(2);
  await question.selectOption({index:1});
  await dialog.getByLabel('Scoring rule').selectOption('replace');
  await dialog.getByRole('radio',{name:/Report/}).check();
  await dialog.getByLabel('Reason for regrading').fill('Incorrect key');
  await dialog.getByRole('button',{name:'Preview regrade'}).click();
  await expect(dialog.getByText('0 → 10 / 10',{exact:false})).toBeVisible();
  await expect(dialog.getByText(/Corrected answers.*Report/)).toBeVisible();
  await dialog.getByRole('button',{name:'Apply reviewed marks'}).click();
  await expect(dialog.getByRole('status')).toContainText('Marks applied');
  const evidence = await page.evaluate(async id => (await fetch((location.pathname.split('/exams')[0]) + '/api/results/' + id + '/review/')).json(), active.id);
  expect(evidence.score).toBe(100);
  expect(evidence.grading_revision).toBe(1);
  expect(evidence.questions[0].solution).toEqual([1]);
});
