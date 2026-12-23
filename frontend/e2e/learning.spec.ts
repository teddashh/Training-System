import {randomBytes} from 'node:crypto';
import {expect,test,type Locator, type Page} from '@playwright/test';
import {login,post} from './exam-helpers';

const url = (value:string) => (process.env.E2E_SUBPATH || '') + value;
const button = (container:Locator|Page, name:string) => container.getByRole('button',{name,exact:true});
async function choose(dialog:Locator, title:string, name:string) {
  const selector = dialog.locator('details').filter({hasText:title});
  await selector.locator('summary').click();
  await selector.getByLabel('Search people',{exact:true}).fill(name);
  await selector.getByRole('checkbox',{name,exact:true}).check();
  await selector.locator('summary').click();
}

test('a supervisor sees an assigned learner and loses access when the roster changes', async ({page,browser})=>{
  test.setTimeout(150000);
  await login(page);
  const suffix = Date.now(), lead = 'lead-' + suffix, member = 'member-' + suffix;
  const password = randomBytes(24).toString('base64url') + 'T8!';
  const level = 'Field-' + suffix, cohort = 'Plant-' + suffix;
  for (const username of [lead, member]) {
    await post(page,'users/',{username,password,display_name:username,role:'learner'});
  }
  await page.goto(url('/people'));
  await button(page,'Training cohorts').click();
  await button(page,'Add level').click();
  const dialog = page.getByRole('dialog');
  await dialog.getByLabel('Level name').fill(level);
  await dialog.getByLabel('Level number').fill(String(1+suffix%9999));
  await button(dialog,'Save level').click();
  await expect(dialog).toBeHidden();
  await button(page,'Add cohort').click();
  await dialog.getByLabel('Cohort name').fill(cohort);
  await expect(dialog.locator('.people-picker')).toHaveCount(0);
  await dialog.getByRole('combobox',{name:'Training level',exact:true}).selectOption({label:level});
  await dialog.getByLabel('Seat limit').fill('1');
  await choose(dialog,'Choose supervisor',lead);
  await choose(dialog,'Choose members',member);
  await button(dialog,'Save cohort').click();
  await expect(dialog).toBeHidden();
  await expect(page.getByText(cohort,{exact:true})).toBeVisible();
  const leadPage = await browser.newPage({baseURL:new URL(page.url()).origin,viewport:{width:375,height:810}});
  try {
    await login(leadPage, lead, password);
    await leadPage.locator('.profile-button').click();
    await button(leadPage,'Training record').click();
    const panel = leadPage.getByRole('dialog');
    await button(panel,'My team').click();
    await button(panel,member).click();
    await expect(panel).toContainText(level);
    await expect(button(panel,'Save training profile')).toHaveCount(0);
    await button(panel,'Training transcript').click();
    await expect(panel.getByText('No completed exams.')).toBeVisible();
    await button(panel,'Schedule').click();
    await expect(panel.getByText('No sessions or deadlines.')).toBeVisible();
    expect(await panel.evaluate(node=>node.scrollWidth<=node.clientWidth)).toBe(true);
    await page.locator('.cohort-row').filter({hasText:cohort}).getByRole('button',{name:'Edit cohort'}).click();
    await dialog.getByRole('button',{name:'Remove '+member}).click();
    await button(dialog,'Save cohort').click();
    await expect(dialog).toBeHidden();
    await button(panel,'My team').click();
    await expect(panel.getByText('No learners match your current supervision.')).toBeVisible();
    await button(page.locator('.people-views'),'People').click();
    await page.getByLabel('Search people',{exact:true}).fill(member);
    await button(page.locator('.people-table tbody tr').filter({hasText:member}),'Training record').click();
    await choose(dialog,'Choose supervisor',lead);
    await dialog.getByLabel('Learning goals').fill('Prepare for inspection');
    await button(dialog,'Save training profile').click();
    await expect(dialog).toBeHidden();
    await button(panel,'Refresh').click();
    await button(panel,member).click();
    await expect(panel).toContainText('Prepare for inspection');
  } finally { await leadPage.close(); }
});

test('teaching and learner calendars show the same session without exposing instructor goals', async ({page,browser})=>{
  test.setTimeout(150000);
  await login(page);
  const suffix = Date.now(), teacher = 'trainer-' + suffix, learner = 'trainee-' + suffix;
  const password = randomBytes(24).toString('base64url') + 'X7!';
  await post(page,'users/',{username:teacher,password,display_name:teacher,role:'course_creator'});
  await post(page,'users/',{username:learner,password,display_name:learner,role:'learner'});
  const trainerPage = await browser.newPage({baseURL:new URL(page.url()).origin});
  const learnerPage = await browser.newPage({baseURL:new URL(page.url()).origin,viewport:{width:390,height:844}});
  async function record(screen:Page) {
    await screen.locator('.profile-button').click();
    await button(screen,'Training record').click();
    return screen.getByRole('dialog',{name:'Training record',exact:true});
  }
  try {
    await login(trainerPage,teacher,password);
    const profile = await record(trainerPage);
    await profile.getByLabel('Learning goals').fill('Instructor-only goals');
    await profile.getByLabel('Professional background').fill('Training facilitator');
    await profile.getByLabel('Areas of expertise').fill('Incident reporting');
    await profile.getByLabel('Office hours').fill('Friday mornings');
    await button(profile,'Save training profile').click();
    await expect(profile).toBeHidden();
    const course = await post<{id:number}>(trainerPage,'courses/',{
      title:'Field practice '+suffix, published:true, delivery_mode:'scheduled', venue:'onsite', duration_minutes:45,
      category:'Synthetic training',description:'Practice immediate reporting.',requires_approval:false,
    });
    const session = await post<{id:number}>(trainerPage,'courses/'+course.id+'/sessions/',{
      title:'Field lab '+suffix,location:'Workshop',starts_at:new Date(Date.now()+86400000).toISOString(),
      ends_at:new Date(Date.now()+90000000).toISOString(),capacity:10,time_zone:'Asia/Taipei',
    });
    const teaching = await record(trainerPage);
    await button(teaching,'Schedule').click();
    await expect(teaching).toContainText('Teaching');
    await expect(teaching).toContainText('Field lab '+suffix);
    await login(learnerPage,learner,password);
    await post(learnerPage,'courses/'+course.id+'/enroll/',{session:session.id});
    const study = await record(learnerPage);
    await button(study,'Schedule').click();
    await expect(study).toContainText('Field lab '+suffix);
    await expect(study).not.toContainText('Teaching');
    await expect(study.locator('.calendar-day strong').first()).toBeVisible();
    await button(study,'Week').click();
    await expect(study.locator('.calendar-day')).toHaveCount(7);
    await study.locator('.calendar-day').filter({has:study.page().locator('strong')}).first().click();
    await expect(button(study,'Day')).toHaveAttribute('aria-pressed','true');
    await expect(study).toContainText('Field lab '+suffix);
    expect(await study.evaluate(node=>node.scrollWidth<=node.clientWidth)).toBe(true);
    await button(study,'Training transcript').click();
    await study.locator('summary').filter({hasText:teacher}).click();
    await expect(study).toContainText('Friday mornings');
    await expect(study).toContainText('Incident reporting');
    await expect(study).not.toContainText('Instructor-only goals');
    expect(await study.evaluate(node=>node.scrollWidth<=node.clientWidth)).toBe(true);
  } finally {
    await trainerPage.close();
    await learnerPage.close();
  }
});
