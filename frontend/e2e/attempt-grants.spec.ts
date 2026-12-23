import { expect, test } from '@playwright/test';
import { login, post } from './exam-helpers';
import { toLocalDateTime } from '../src/datetime';

const url = (path: string) => (process.env.E2E_SUBPATH || '') + path;

test('an instructor can schedule and revoke a single extra attempt without raising the normal limit', async ({page,browser}) => {
  test.setTimeout(150_000);
  await login(page);
  const id = Date.now(), title = 'Retake ' + id;
  const email = 'retake-' + id + '@example.com';
  const password = crypto.randomUUID() + 'Aa5!';
  await post(page, 'users/', {username:'retake-' + id, email, password, display_name:'Retake learner', role:'learner'});
  const exam = await post<{id:number}>(page, 'exams/', {
    title, max_attempts:1, published:true, style:'standard',
    questions:[{type:'single', description:'Choose the first option', options:['A','B'], solution:[0], points:10}],
  });
  const learner = await browser.newPage({baseURL:new URL(page.url()).origin});
  try {
    await login(learner, email, password);
    const path = 'exams/' + exam.id + '/';
    const first = await post<{id:string}>(learner, path + 'start/', {});
    await post(learner, 'attempts/' + first.id + '/', {answers:{}});
    await page.goto(url('/exams?view=library'));
    const card = page.locator('.exam-card').filter({hasText:title});
    async function change(operation:string) {
      await card.locator('summary').click();
      await card.getByRole('button',{name:'Individual attempt limits'}).click();
      const dialog = page.getByRole('dialog',{name:'Participant attempt limit'});
      await dialog.getByLabel('Email, username or employee ID').fill(email);
      await dialog.getByLabel('Change to make').selectOption(operation);
      if (operation === 'grant') {
        const local = await page.evaluate(() => new Date().toISOString());
        await dialog.getByLabel('Extra attempt opens').fill(toLocalDateTime(local));
        await dialog.getByLabel('Last time to start').fill(toLocalDateTime(new Date(Date.parse(local)+3600000).toISOString()));
      }
      const saved = page.waitForResponse(res => res.url().endsWith('/'+path+'budget/') && res.request().method()==='POST');
      await dialog.getByRole('button',{name:'Save settings'}).click();
      expect((await saved).status()).toBe(200);
      await expect(dialog).toBeHidden();
    }
    const remaining = async () => (await (await learner.request.get(url('/api/'+path+'budget/'))).json()).attempts_remaining;
    expect(await remaining()).toBe(0);
    await change('grant');
    expect(await remaining()).toBe(1);
    await change('revoke');
    expect(await remaining()).toBe(0);
    await change('grant');
    const second = await post<{id:string}>(learner, path+'start/', {});
    expect(second.id).not.toBe(first.id);
    await post(learner, 'attempts/' + second.id + '/', {answers:{}});
    expect(await remaining()).toBe(0);
  } finally {
    await learner.close();
  }
});
