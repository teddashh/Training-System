import { expect, test } from '@playwright/test';
import { login, post } from './exam-helpers';

const url = (path: string) => (process.env.E2E_SUBPATH || '') + path;

test('an organizer restricts enrollment and an invited learner completes the required course', async ({page, browser}) => {
  test.setTimeout(120_000);
  await login(page);
  const username = 'admission-' + Date.now();
  const password = crypto.randomUUID() + 'Aa5!';
  const email = username + '@example.com';
  await post(page, 'users/', {username, email, password, display_name: 'Taylor Admission', role: 'learner', department: 'Operations'});
  const lesson = (title: string) => post<{id: number}>(page, 'courses/', {
    title: title + username, delivery_mode: 'self_paced', published: true, blocks: [{type: 'text', text: 'Safety review'}],
  });
  const prior = await lesson('Basics ');
  const next = await lesson('Advanced ');
  await page.goto(url(`/authoring?course=${next.id}&action=edit`));
  const settings = page.getByRole('dialog', {name: 'Course settings'});
  await settings.locator('details.course-options > summary').click();
  await settings.getByLabel('Hide from the course catalog').check();
  await settings.getByLabel('Registration starts').fill('2020-01-01T08:30');
  await settings.getByLabel('Registration ends').fill('2099-01-01T17:30');
  await settings.getByRole('combobox', {name: 'Prerequisite course', exact: true}).selectOption(String(prior.id));
  await settings.getByRole('button', {name: 'Save course'}).click();
  await expect(settings).toBeHidden();
  const invite = await post<{url:string}>(page, `courses/${next.id}/registration-link/`, {});
  const learner = await browser.newPage({baseURL: new URL(page.url()).origin, viewport: {width:390, height:844}});
  try {
    await login(learner, email, password);
    await learner.goto(url('/my-training'));
    await learner.getByRole('button', {name:'Join by code'}).click();
    await learner.getByLabel('Registration code').fill(invite.url.split('#')[1]);
    await learner.getByRole('button', {name:'Open registration'}).click();
    await expect(learner.getByText('Complete the prerequisite course before registering.')).toBeVisible();
    await expect(learner.getByRole('link', {name:'Basics ' + username})).toBeVisible();
    await expect(learner.getByRole('button', {name:'Register', exact:true})).toBeDisabled();
    expect(await learner.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    await post(learner, `courses/${prior.id}/complete/`, {});
    await learner.reload();
    await learner.getByRole('button', {name:'Register', exact:true}).click();
    await expect(learner.getByText("You're registered")).toBeVisible();
    await learner.getByRole('link', {name:'Go to My Training'}).click();
    await expect(learner.getByText('Advanced ' + username, {exact:true})).toBeVisible();
  } finally {
    await learner.close();
  }
});
