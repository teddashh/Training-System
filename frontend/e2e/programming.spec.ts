import { test, expect, type Page } from '@playwright/test';
import { login } from './exam-helpers';

const base = process.env.E2E_SUBPATH || '';
const service = async (page:Page) => {
  await page.route('**/api/auth/session/', async route => {
    const response = await route.fetch();
    const data = await response.json();
    data.options.programming_languages = ['python','cpp'];
    await route.fulfill({response,json:data});
  });
};

test('authoring only offers configured languages and submits classroom tests as definitions', async ({page}) => {
  test.setTimeout(120_000);
  await service(page);
  await login(page);
  await page.goto(base + '/exams?action=create');
  const editor = page.getByRole('dialog',{name:'Create exam'});
  await editor.getByLabel('Exam title',{exact:true}).fill('Programming workshop');
  const select = editor.getByLabel('Question 1 type');
  await expect(select.locator('option[value="code"]')).toHaveCount(1);
  await select.selectOption('code');
  await editor.getByLabel('Question 1 content').fill('Complete the transformation.');
  const language = editor.getByRole('combobox',{name:'Programming language'});
  await expect(language.locator('option')).toHaveText(['Python','C++']);
  await language.selectOption('cpp');
  await editor.getByLabel('Starter code').fill('starter');
  await editor.getByLabel('Standard input').fill('sample');
  await editor.getByLabel('Expected output').fill('answer');
  await editor.getByRole('button',{name:'Add hidden test'}).click();
  const second = editor.getByRole('group',{name:'Hidden test 2'});
  await second.getByRole('combobox',{name:'Test method'}).selectOption('custom');
  await second.getByLabel('Test harness').fill('prefix {{submission}} suffix');
  await second.getByLabel('Expected output').fill('checked');
  await second.getByLabel('Weight').fill('4');
  for (const width of [390,1440]) {
    await page.setViewportSize({width,height:844});
    expect(await editor.evaluate(el=>el.scrollWidth-el.clientWidth)).toBeLessThanOrEqual(1);
  }
  await page.route('**/api/exams/', route => route.request().method()==='POST'
    ? route.fulfill({status:201,json:{}}) : route.continue());
  const saving = page.waitForRequest(r=>r.url().endsWith('/api/exams/') && r.method()==='POST');
  await editor.getByRole('button',{name:'Save exam'}).click();
  const item = (await saving).postDataJSON().questions[0];
  expect(item).toMatchObject({type:'code',options:[], solution:[{language:'cpp', starter_code:'starter', tests:[
    {kind:'stdin',stdin:'sample',expected:'answer',weight:1},
    {kind:'custom',harness:'prefix {{submission}} suffix',expected:'checked',weight:4},
  ]}]});
});

const sample = {
  id:21, type:'code', points:10, description:'Transform the input.', options:[],
  program:{language:'python',starter_code:'starter'},
};
const queued = {id:crypto.randomUUID(), status:'queued'};
const checked = {...queued, status:'done', result:{passed:false,earned:1,possible:3,cases:[
  {weight:1,status:'passed'}, {weight:2,status:'wrong_answer'},
]}};

for (const preview of [false,true]) test('program checks follow saved revisions and discard stale results in ' + (preview?'previews':'attempts'), async ({page}) => {
  test.setTimeout(120_000);
  await service(page);
  await login(page);
  const id = crypto.randomUUID();
  const path = (preview?'previews':'attempts')+'/'+id+'/';
  let answers:Record<string,string> = {};
  let revision = 0;
  const paper = () => ({id, exam_id:1, title:'Programming', status:'in_progress', style:'standard', number:1,
    ...(preview?{preview_mode:'unrestricted'}:{}), allow_skip:true, deadline:null,
    server_time:new Date().toISOString(), question_count:1, questions:[sample], answers,
    answer_revision:revision, manual_grades:{}, review_available:true, pass_score:70,
  });
  await page.route('**/api/'+path, async route=>{
    const request = route.request();
    if (request.method()==='PATCH') {
      answers=request.postDataJSON().answers;
      revision++;
    }
    await route.fulfill({json: request.method()==='POST' ? {...paper(),status:'graded',code_results:{21:checked},
      score:33,passed:false,manual_grades:{21:{source:'judge',points:3}}} : paper()});
  });
  const launches:unknown[]=[];
  await page.route('**/api/'+path+'code/21/**', async route=>{
    const request = route.request();
    if (request.method()==='POST') {
      launches.push(request.postDataJSON());
      await route.fulfill({status:202,json:{...queued,answer_revision:revision}});
    } else {
      expect(new URL(request.url()).searchParams.get('id')).toEqual(queued.id);
      await route.fulfill({json:{...checked,answer_revision:revision}});
    }
  });
  await page.goto(base+'/'+(preview?'preview':'attempt')+'/'+id);
  const source = page.getByRole('textbox',{name:'Source code'});
  await expect(source).toBeVisible({timeout:15_000});
  await page.getByRole('button',{name:'Use starter code'}).click();
  await expect(source).toHaveValue('starter');
  const run = page.getByRole('button',{name:'Run tests'});
  await source.fill('first answer');
  await run.click();
  expect(launches).toEqual([{answer:'first answer', answer_revision:revision}]);
  await expect(page.getByText('Wrong answer',{exact:false})).toBeVisible({timeout:15_000});
  await source.fill('second answer');
  await expect(page.getByText('Wrong answer',{exact:false})).toHaveCount(0);
  await run.click();
  await expect(page.getByText('Wrong answer',{exact:false})).toBeVisible({timeout:15_000});
  expect(launches[1]).toEqual({answer:'second answer',answer_revision:revision});
  await page.getByRole('button',{name:'Finish and submit'}).click();
  await page.getByRole('dialog').getByRole('button',{name:'Confirm submission'}).click();
  await expect(page.locator('.response-review')).toContainText('Wrong answer');
  await expect(page.locator('.response-review')).toContainText('Program grading');
  await expect(page.locator('.response-review')).not.toContainText('Instructor review');
});

test('bank and practice checks poll the current job without exposing hidden test data', async ({page}) => {
  test.setTimeout(120_000);
  await service(page);
  await login(page);
  await page.route('**/api/question-bank/**', async route=>{
    const req=route.request();
    const url = new URL(req.url());
    if (url.pathname.endsWith('/check/')) {
      if (req.method()==='POST') {
        expect(req.postDataJSON()).toEqual({answer:'bank answer'});
        await route.fulfill({status:202,json:{code:queued,points:null,maximum:10}});
      } else {
        expect(url.searchParams.get('id')).toEqual(queued.id);
        await route.fulfill({json:{code:checked,points:3,maximum:10}});
      }
    } else {
      const rows=[{...sample, category:'Training',archived:false, program:undefined,
        solution:[{language:'python', starter_code:'starter',tests:[{kind:'stdin',stdin:'PRIVATE',expected:'HIDDEN'}]}]}];
      await route.fulfill({json:url.searchParams.has('page_size') ? {results:rows,count:1,page:1,pages:1,page_size:25} : rows});
    }
  });
  await page.goto(base+'/question-bank');
  await page.getByRole('button',{name:'Try question'}).click();
  const trial = page.getByRole('dialog',{name:'Try question'});
  await trial.getByLabel('Source code').fill('bank answer');
  await trial.getByRole('button',{name:'Check answer'}).click();
  await expect(trial).toContainText('Wrong answer',{timeout:12_000});
  await expect(trial).not.toContainText('PRIVATE');
  await expect(trial).not.toContainText('HIDDEN');
  await page.keyboard.press('Escape');
  await page.route('**/api/exams/',async route=>{
    const response = await route.fetch();
    const exams = await response.json();
    await route.fulfill({response,json:[{...exams[0],id:783,title:'Practice coding',practice_count:1,available_to_me:true,
      published:true,can_manage:true,starts_at:null,ends_at:null}]});
  });
  let sent = false;
  await page.route('**/api/exams/783/practice/',async route=>{
    const post=route.request().method()==='POST';
    if (post) {
      expect(route.request().postDataJSON()).toMatchObject({question:21,answer:'learner answer',revision:'draft-1'});
      sent = true;
    }
    await route.fulfill({json:{questions:[sample],revision:sent?'draft-2':'draft-1',results:sent?{
      21:{answer:'learner answer',tries:1,seconds:1,points:post?null:3,code:post?queued:checked},
    }:{}}});
  });
  await page.setViewportSize({width:390,height:844});
  await page.goto(base+'/exams');
  await page.getByRole('button',{name:'Practice',exact:true}).click();
  const practice = page.getByRole('dialog',{name:/Practice/});
  await practice.getByLabel('Source code').fill('learner answer');
  await practice.getByRole('button',{name:'Check answer'}).click();
  await expect(practice).toContainText('Wrong answer',{timeout:12_000});
  await expect(practice).toContainText('3 / 10');
  await practice.getByRole('button',{name:'Try again'}).click();
  await expect(practice.getByLabel('Source code')).toHaveValue('learner answer');
  await expect(practice).not.toContainText('Wrong answer');
  expect(await practice.evaluate(el=>el.scrollWidth-el.clientWidth)).toBeLessThanOrEqual(1);
});
