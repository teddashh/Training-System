import { expect, test } from '@playwright/test';
import { login, post } from './exam-helpers';

test('an instructor sets decimal points and checks partial credit after reopening the bank', async ({page}) => {
  await login(page);
  const description = 'Review gates ' + Date.now();
  await post(page, 'question-bank/', {
    type:'multiple', description, options:['Notify','Record','Check','Delete'], solution:[0,1,2], points:10,
  });
  await page.goto((process.env.E2E_SUBPATH || '') + '/question-bank');
  const row = page.locator('.question-bank-table tbody tr').filter({hasText:description});
  await row.getByRole('button', {name:'Edit', exact:true}).click();
  const dialog = page.getByRole('dialog');
  await dialog.getByLabel('Points', {exact:true}).fill('2.5');
  await dialog.getByLabel('Allow partial credit', {exact:true}).check();
  await dialog.getByRole('button', {name:'Save question'}).click();
  await expect(dialog).toHaveCount(0);
  await page.reload();
  await row.getByRole('button', {name:'Try question'}).click();
  const check = dialog.getByRole('button', {name:'Check answer'});
  const status = dialog.getByRole('status');
  for (const [option,points] of [['Notify','0.83'], ['Check','1.67'], ['Delete','0.83']]) {
    await dialog.getByRole('checkbox', {name:new RegExp('^[A-D] ' + option + '$')}).check();
    await check.click();
    await expect(status).toContainText(points + ' / 2.5');
  }
});
