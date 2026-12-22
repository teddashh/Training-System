import { expect, test } from '@playwright/test';
import { login, post } from './exam-helpers';

const url = (path: string) => (process.env.E2E_SUBPATH || '') + path;

test('a single participant import can enroll and later withdraw a learner without removing their account', async ({page}) => {
  test.setTimeout(90_000);
  await login(page);
  const username = 'participant-' + Date.now();
  const lesson = await post<{id:number}>(page, 'courses/', {
    title: 'CSV ' + username, delivery_mode: 'self_paced', published: true, blocks: [{type: 'text', text: 'Introduction'}],
  });
  const enrollments = async () => (await (await page.request.get(url(`/api/courses/${lesson.id}/enrollments/?status=all`))).json()).results;
  await page.goto(url('/people'));
  for (const remove of [false, true]) {
    await page.getByRole('button', {name:'Import participants'}).click();
    const dialog = page.getByRole('dialog', {name:'Import participants'});
    const select = dialog.getByRole('combobox', {name:'Course enrollment'});
    await expect(select).toBeVisible();
    await select.selectOption(String(lesson.id));
    await dialog.getByRole('button', {name:'Use Yaksh template'}).click();
    const csv = dialog.getByLabel('CSV content');
    const header = (await csv.inputValue()).split('\n')[0];
    await csv.fill(header + '\nAri,Tan,' + username + '@example.test,' + username + ',,Office,Operations,,' + remove + '\n');
    await dialog.getByRole('button', {name:'Validate preview'}).click();
    await expect(dialog.getByText(remove ? /Removed 1/ : /Enrolled 1/)).toBeVisible();
    if (!remove) expect(await enrollments()).toEqual([]);
    const submit = dialog.getByRole('button', {name:'Apply enrollment changes'});
    await expect(submit).toBeEnabled();
    await dialog.getByLabel('Email participants about enrollment changes').check();
    await expect(submit).toBeDisabled();
    await dialog.getByLabel('Email participants about enrollment changes').uncheck();
    await dialog.getByRole('button', {name:'Validate preview'}).click();
    await submit.click();
    await expect(dialog.getByText('Enrollment changes saved.')).toBeVisible();
    await dialog.getByRole('button', {name:'Close', exact:true}).last().click();
    await expect(dialog).toBeHidden();
    expect(await enrollments()).toMatchObject([{status:remove ? 'removed' : 'approved', person:'Ari Tan', username, active:true}]);
  }
});
