import { expect, test, type FrameLocator, type Page } from '@playwright/test';
import { existsSync, readFileSync } from 'node:fs';
import { execFileSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { preview, type PreviewServer } from 'vite';
import { csrfHeaders, login, post, startInPlayer } from './exam-helpers';

const root = fileURLToPath(new URL('../', import.meta.url));
const base = '/Training-System/demo/';
let server: PreviewServer;
let url: string;
test.beforeAll(async () => {
  test.setTimeout(180000);
  if (!existsSync(root + 'dist-demo/courses/handover-zh-TW.zip')) {
    execFileSync('npm', ['run', 'build:demo'], {cwd: root});
  }
  server = await preview({root, configFile:false, base, build:{outDir:'dist-demo'}, preview:{host:'127.0.0.1',port:0}});
  const address = server.httpServer.address();
  if (!address || typeof address === 'string') throw Error('No preview port');
  url = 'http://127.0.0.1:' + address.port + base;
});
test.afterAll(async () => { await server?.close(); });

async function answer(frame: FrameLocator, choices: number[], correct = true) {
  for (const i of choices) await frame.locator('.choice').nth(i).click();
  await frame.locator('.primary').click();
  await expect(frame.locator(correct ? '.right' : '.wrong')).toBeVisible();
  await frame.locator('.primary').click();
}

async function lessons(frame: FrameLocator) {
  for (let page = 1; page <= 3; page++) {
    await expect(frame.locator('.teaching small')).toContainText(page + ' / 3', {timeout:20000});
    await expect(frame.locator('.worked')).toBeVisible();
    await expect(frame.locator('.choice')).toHaveCount(0);
    await frame.locator('.primary').click();
  }
  await expect(frame.locator('.checklist li')).toHaveCount(3);
}

async function complete(frame: FrameLocator) {
  await frame.locator('.summary .primary').click();
  await expect(frame.locator('.completed')).toBeVisible();
  await expect(frame.locator('header')).toContainText('100%');
}

test('training precedes optional practice, resumes across languages and never grades practice', async ({page}) => {
  test.setTimeout(90000);
  await page.setViewportSize({width: 390, height: 850});
  await page.goto(url + '?lang=zh-TW&course=handover');
  const frame = page.frameLocator('.scorm-frame');
  const close = page.locator('.learning-player .modal-footer .primary');
  await lessons(frame);
  await frame.locator('.practice').click();
  await answer(frame, [3,1]);
  await answer(frame, [0], false);
  await expect(frame.locator('.board small').last()).toContainText('補救演練');
  await page.locator('.learning-player .language-picker select').selectOption('es');
  await expect(frame.locator('.board small').last()).toContainText('Recuperación');
  await close.click();
  await expect(close).toHaveCount(0);
  const card = page.locator('[data-course="handover"]');
  await expect(card.locator('.case-result')).toContainText('75%');
  await page.reload();
  await card.locator('.primary').click();
  await answer(frame, [1]);
  for (const n of [0,1,2]) await frame.locator('.choice').nth(n).click();
  await frame.locator('.primary').click();
  await expect(frame.locator('.wrong')).toBeVisible();
  await expect(frame.locator('.choice b').first()).toHaveText('1×');
  await frame.locator('.primary').click();
  await answer(frame, [1]);
  await expect(frame.locator('.summary details')).toHaveCount(5);
  await complete(frame);
  await close.click();
  await expect(close).toHaveCount(0);
  await card.locator('.primary').click();
  await lessons(frame);
  await frame.locator('.practice').click();
  for (const picks of [[1,3],[2],[2,0,1],[1]]) await answer(frame,picks);
  await complete(frame);
  await close.click();
  await expect(close).toHaveCount(0);
  await card.locator('button.btn:not(.primary)').click();
  const sessions = page.getByRole('dialog').locator('details');
  // Switching language, explicitly resuming, and retrying each launch a fresh SCORM session.
  await expect(sessions).toHaveCount(4);
  await sessions.first().locator('summary').click();
  await expect(sessions.first().locator('strong')).toHaveCount(4);
  await sessions.nth(1).locator('summary').click();
  await expect(sessions.nth(1).locator('strong')).toHaveCount(5);
  await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await page.locator('.demo-bar select').selectOption('learner');
  await expect(page.locator('.demo-bar select')).toHaveValue('learner');
  await expect(card.locator('.text-btn')).toHaveCount(0);
  await expect(card.locator('.case-result')).toHaveCount(0);
  await expect(card.locator('.primary')).toBeVisible();
  await card.locator('.primary').click();
  await expect(frame.locator('.guidance')).toHaveCount(0);
  await frame.locator('.teaching .primary').click();
  await close.click();
  await expect(close).toHaveCount(0);
  await page.locator('.demo-bar select').selectOption('admin');
  await card.locator('button.text-btn').click();
  const latest = page.getByRole('dialog').locator('details').first();
  await latest.locator('summary').click();
  await latest.locator('textarea').fill('Recheck <A17> before loading');
  await latest.locator('form button').click();
  await expect(latest.getByRole('status')).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await page.locator('.demo-bar select').selectOption('learner');
  await expect(card.locator('.text-btn')).toHaveCount(0);
  await card.locator('.primary').click();
  await expect(frame.locator('.teaching small')).toContainText('2 / 3');
  await expect(frame.locator('.guidance p')).toHaveText('Recheck <A17> before loading');
});

test('downloaded SCORM 2004 package resumes and reports all four decisions through the isolated LMS', async ({page}) => {
  test.setTimeout(150000);
  await page.goto(url + '?lang=zh-TW');
  const download = page.waitForEvent('download');
  await page.locator('[data-course="handover"] a[href$=".zip"]').click();
  const file = await download;
  expect(file.suggestedFilename()).toBe('handover-zh-TW.zip');
  await login(page);
  const course = await post<{id:number}>(page,'courses/',{title:'Handover ' + Date.now(),published:true,blocks:[]});
  const uploaded = await page.request.post('/api/courses/' + course.id + '/upload/', {
    headers: await csrfHeaders(page),
    multipart: { file: {name:file.suggestedFilename(), mimeType:'application/zip', buffer:readFileSync(await file.path())} },
  });
  expect(uploaded.ok()).toBeTruthy();
  const entry = '/courses?course=' + course.id + '&action=learn';
  const frame = page.frameLocator('.scorm-frame').frameLocator('#sco');
  const close = page.locator('.learning-player .modal-footer .primary');
  await page.goto(entry);
  await lessons(frame);
  await frame.locator('.practice').click();
  await frame.locator('.choice').nth(1).click();
  await close.click();
  await expect(close).toHaveCount(0);
  await page.goto(entry);
  await frame.locator('.choice').first().waitFor({timeout: 20000});
  await expect(frame.locator('.choice').nth(1)).toHaveAttribute('aria-pressed', 'true');
  await answer(frame, [3]);
  await close.click();
  await expect(close).toHaveCount(0);
  await page.goto(entry);
  await frame.locator('.choice').first().waitFor({timeout: 20000});
  await expect(frame.locator('.board small').last()).toContainText('2 / 4');
  await answer(frame,[0],false);
  await answer(frame,[1]);
  await answer(frame,[0,1,2],false);
  await answer(frame,[1]);
  await expect(frame.locator('.summary details')).toHaveCount(5);
  await complete(frame);
  await close.click();
  await expect(close).toHaveCount(0);
  const path = 'courses/' + course.id + '/scorm-sessions/';
  const previous = await (await page.request.get('/api/' + path + '?mine=1')).json();
  expect(previous.items[0]).toMatchObject({status:'completed',score:null});
  const feedback = await page.request.post('/api/' + path, {
    headers: await csrfHeaders(page), data: {session: previous.items[0].id, feedback: 'Reconcile A17'},
  });
  expect(feedback.ok()).toBeTruthy();
  await page.goto(entry);
  await expect(frame.locator('.guidance p')).toHaveText('Reconcile A17', {timeout:20000});
  await lessons(frame);
  await frame.locator('.practice').click();
  for (const picks of [[1,3],[2],[2,0,1],[1]]) await answer(frame, picks);
  await complete(frame);
  await close.click();
  await expect(close).toHaveCount(0);
  const report = await page.request.get('/api/' + path + '?mine=1');
  expect(report.ok()).toBeTruthy();
  const {items} = await report.json();
  expect(items[0]).toMatchObject({status:'completed',score:null});
  expect(items[0].interactions).toHaveLength(4);
  expect(items[1]).toMatchObject({status:'completed',score:null});
  expect(items[1].interactions).toHaveLength(5);
  expect(items[0].interactions[2]).toMatchObject({type:'sequencing',result:'correct'});
});

test('on a phone, each case has usable source records and a reversible decision', async ({page}) => {
  test.setTimeout(90000);
  await page.setViewportSize({width:320,height:760});
  const frame = page.frameLocator('.scorm-frame');
  await page.goto(url + '?lang=zh-TW&course=handover');
  const slider = frame.locator('.workbench input');
  await expect(slider).toBeVisible();
  await slider.fill('108');
  await expect(frame.locator('.lot-totals')).toContainText('待判 · 12');
  await expect(frame.locator('.worked')).toBeVisible();
  const close = page.locator('.learning-player .modal-footer .primary');
  await close.click();
  await expect(close).toHaveCount(0);
  for (const [slug,expected] of [['payments','5806'],['ai','保證'],['digital-tools','8,920']]) {
    await page.locator('[data-course="' + slug + '"] .primary').click();
    await frame.locator('.sources button').last().click();
    await expect(frame.locator('.workbench dl')).toContainText(expected);
    await frame.locator('.sources button').first().click();
    await expect(frame.locator('.workbench dl')).not.toContainText(expected);
    await expect(frame.locator('.worked')).toBeVisible();
    expect(await frame.locator('body').evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
    await close.click();
    await expect(close).toHaveCount(0);
  }
});

test('completion unlocks the separate, shuffled exam with a reviewable submitted result', async ({page}) => {
  test.setTimeout(90000);
  await page.goto(url+'?lang=en');
  const card = page.locator('[data-course="handover"]');
  await page.locator('.demo-bar select').selectOption('learner');
  await expect(card.locator('.text-btn')).toHaveCount(0);
  await expect(card.locator('.final-exam')).toBeVisible();
  await expect(card.locator('.final-exam a')).toHaveCount(0);
  await card.locator('.case-actions .primary').click();
  const frame = page.frameLocator('.scorm-frame');
  await lessons(frame);
  // The learner may complete without answering any practice questions.
  await complete(frame);
  await page.locator('.learning-player .modal-footer .primary').click();
  await card.locator('.final-exam a').click();
  const preflight = page.getByRole('dialog');
  await expect(preflight).toContainText('Shift handover assessment',{timeout:15000});
  await preflight.locator('.modal-footer .primary').click();
  await sitHandoverExam(page);
  await page.goto(url);
  await expect(card.locator('.final-exam')).toContainText('100');
  await card.locator('.final-exam a').click();
  await expect(page.locator('.result-score')).toContainText('100');
});

const bank: {prompt:string;choices:string[];answer:number;explanation:string}[] =
    JSON.parse(readFileSync(root+'demo/showcase/finals.json','utf8'))['demo-handover'].questions;

async function sitHandoverExam(page: Page, questions = bank) {
  const sheet = page.locator('.question-paper');
  for (let i=0;i<questions.length;i++) {
    await expect(sheet.getByRole('radio')).toHaveCount(questions[0].choices.length);
    const prompt = await sheet.innerText();
    const current = questions.find(q=>prompt.includes(q.prompt))!;
    expect(current).toBeDefined();
    await sheet.getByText(current.choices[current.answer],{exact:true}).click();
    await expect(sheet).not.toContainText('Correct answer');
    await sheet.locator('.question-paper-footer .primary').click();
  }
  await page.getByRole('dialog').getByRole('button',{name:'Confirm submission',exact:true}).click();
  await expect(page.locator('.result-score')).toContainText('100');
}

test('a self-hosted course can require SCORM completion before a separate native exam', async ({page, browser}) => {
  test.setTimeout(150000);
  const instructor = await instructorFile(page,'en');
  await login(page);
  const title = 'Release after handover ' + Date.now();
  const course = await post<{id:number}>(page,'courses/',{title,published:true,blocks:[]});
  const uploaded = await page.request.post('/api/courses/' + course.id + '/upload/', {
    headers: await csrfHeaders(page),
    multipart:{file:{name:'handover-en.zip',mimeType:'application/zip',buffer:readFileSync(root+'dist-demo/courses/handover-en.zip')}},
  });
  expect(uploaded.ok()).toBeTruthy();
  const edit = '/authoring?course='+course.id+'&action=edit';
  await page.goto(edit);
  const link = await importPaper(page,instructor);
  const options = await (await page.request.get('/api/courses/'+course.id+'/assessments/')).json();
  expect(options.linked).toMatchObject([{published:false,release:'after_completion',question_count:5}]);
  const [exam] = options.linked;
  const gate = link.getByRole('checkbox',{name:'Open this exam after course completion'});
  await gate.click();
  await expect(gate).not.toBeChecked();
  await gate.click();
  await expect(link).toContainText('This setting applies to this course only.');
  await page.reload();
  await expect(gate).toBeChecked();
  await link.getByRole('button',{name:'Publish quiz',exact:true}).click();
  const dialog = page.getByRole('dialog',{name:'Publish quiz',exact:true});
  await expect(dialog).toContainText('when they complete it');
  await dialog.getByRole('button',{name:'Publish quiz',exact:true}).click();
  await expect(link.getByText('Published',{exact:true})).toBeVisible();

  const learner = await browser.newPage({baseURL:new URL(page.url()).origin,viewport:{width:390,height:820}});
  try {
    await login(learner,'learner1@example.com');
    const path = 'courses/'+course.id+'/';
    await post(learner,path+'enroll/',{});
    await learner.goto('/courses?course='+course.id+'&action=learn');
    const frame = learner.frameLocator('.scorm-frame').frameLocator('#sco');
    await lessons(frame);
    const denied = await learner.request.post('/api/exams/'+exam.id+'/start/',{headers:await csrfHeaders(learner),data:{}});
    expect(denied.status()).toBe(404);
    await complete(frame);
    const close = learner.locator('.learning-player .modal-footer .primary');
    await close.click();
    await expect(close).toHaveCount(0);
    const learned = await (await learner.request.get('/api/'+path)).json();
    expect(learned.assessments).toMatchObject([{id:exam.id,release:'after_completion',available_to_me:true}]);
    await startInPlayer(learner,exam.id);
    await sitHandoverExam(learner);
    const sessions = await (await learner.request.get('/api/'+path+'scorm-sessions/?mine=1')).json();
    expect(sessions.items[0]).toMatchObject({status:'completed',score:null});
  } finally {
    await learner.close();
  }
});

test('course managers link two papers and learners see both unlocked papers after completion',async({page})=>{
  await page.goto(url+'?lang=en');
  const card=page.locator('[data-course=handover]');
  await expect(card.locator('.final-exam')).toHaveCount(1);
  const settings=url+'?route='+encodeURIComponent(base+'authoring?course=9&action=edit');
  await page.goto(settings);
  const editor=page.locator('.course-assessments');
  const choices=editor.getByLabel('Existing quiz',{exact:true});
  const extra='Supplier payment';
  const option=choices.locator('option').filter({hasText:extra});
  await choices.selectOption((await option.getAttribute('value'))!);
  await editor.getByRole('button',{name:'Attach quiz',exact:true}).click();
  const row=editor.locator('.assessment-link').filter({hasText:extra});
  await row.getByRole('checkbox').click();
  await expect(row).toContainText('This setting applies to this course only.');
  await page.goto(url);
  await page.locator('.demo-bar select').selectOption('learner');
  await expect(card.locator('.text-btn')).toHaveCount(0);
  await expect(card.locator('.exam-start')).toHaveCount(0);
  await card.locator('.case-actions .primary').click();
  const frame=page.frameLocator('.scorm-frame');
  await lessons(frame);
  await complete(frame);
  await page.locator('.learning-player .modal-footer .primary').click();
  await expect(card.locator('.exam-start')).toHaveCount(2);
  await card.locator('.final-exam').filter({hasText:extra}).locator('.exam-start').click();
  await expect(page.getByRole('dialog')).toContainText(extra);
});

test('a mandatory Taiwan starter course reaches qualified status through the demo learner workspace', async ({page}) => {
  test.setTimeout(90_000);
  const title = '製造現場的跨班交接與工單追蹤';
  const items = JSON.parse(readFileSync(root+'../shared/curriculum/TW.json','utf8'));
  const paper = items.find((item: {title: string}) => item.title === title);
  const workspace = (path: string) => url+'?lang=en&route='+encodeURIComponent(base+path);
  await page.goto(workspace('settings'));
  await page.getByRole('button',{name:'Browse courses'}).click();
  const catalog = page.getByRole('dialog');
  await catalog.getByLabel('Country').selectOption('TW');
  const row = catalog.locator('article').filter({hasText:title});
  await row.getByRole('checkbox').check();
  await catalog.getByRole('checkbox',{name:'Require a passing exam for training completion'}).check();
  await catalog.getByRole('button',{name:'Add drafts (1)'}).click();
  await row.getByRole('button',{name:'Edit course',exact:true}).click();
  const link = page.locator('.assessment-link').filter({hasText:title});
  await expect(link.getByText('Required exam',{exact:true})).toBeVisible();
  const id = new URL(page.url()).searchParams.get('course');
  expect(id).toBeTruthy();
  await link.getByRole('button',{name:'Publish quiz',exact:true}).click();
  await page.getByRole('dialog',{name:'Publish quiz',exact:true}).getByRole('button',{name:'Publish quiz'}).click();
  await expect(link.getByText('Published',{exact:true})).toBeVisible();
  await page.getByRole('button',{name:'Publish course',exact:true}).click();
  await expect(link).toHaveCount(0);
  await page.goto(url);
  await page.locator('.demo-bar select').selectOption('learner');
  await expect(page.locator('.case-grid article')).toHaveCount(4);
  await page.setViewportSize({width:390,height:844});
  await page.goto(workspace('courses?course='+id+'&action=learn'));
  const lesson = page.locator('.lesson-content');
  await expect(lesson).toContainText('先把數量對起來');
  await expect(lesson.locator('.required-exam')).toContainText('Complete the course to unlock');
  await lesson.getByRole('button',{name:'Mark as completed'}).click();
  await lesson.getByRole('link',{name:'Take assessment'}).click();
  await page.getByRole('dialog',{name:'Exam instructions'}).getByRole('button',{name:'Start exam'}).click();
  await sitHandoverExam(page, paper.questions);
  await page.goto(workspace('my-training'));
  const card = page.locator('.course-card').filter({hasText:title});
  await expect(card).toContainText('Training completed');
  await card.getByRole('button',{name:'My course progress'}).click();
  await expect(page.getByRole('dialog').getByText('Qualified',{exact:true})).toBeVisible();
});

test('an instructor adds a Taiwan pair once, then publishes its exam independently in the course editor',async({page})=>{
  const settings=url+'?lang=en&route='+encodeURIComponent(base+'settings');
  await page.goto(settings);
  const title='製造現場的跨班交接與工單追蹤';
  const catalog=page.getByRole('dialog');
  const row=catalog.locator('article').filter({hasText:title});
  async function browse() {
    await page.getByRole('button',{name:'Browse courses'}).click();
    await catalog.getByLabel('Country').selectOption('TW');
  }
  await browse();
  await row.getByRole('checkbox').check();
  await catalog.getByRole('button',{name:'Add drafts (1)'}).click();
  await expect(row.getByRole('checkbox')).toBeDisabled();
  await row.getByRole('button',{name:'Edit course',exact:true}).click();
  await expect(page.getByLabel('Course title',{exact:true})).toHaveValue(title);
  const link=page.locator('.assessment-link').filter({hasText:title});
  await expect(link.getByRole('checkbox')).toBeChecked();
  await link.getByRole('button',{name:'Publish quiz',exact:true}).click();
  const confirm=page.getByRole('dialog',{name:'Publish quiz',exact:true});
  await expect(confirm).toContainText('when they complete it');
  await confirm.getByRole('button',{name:'Publish quiz',exact:true}).click();
  await expect(link.getByText('Published',{exact:true})).toBeVisible();
  await page.goto(settings);
  await browse();
  await expect(row.getByRole('checkbox')).toBeDisabled();
  await row.getByRole('button',{name:'Edit course',exact:true}).click();
  await expect(link.getByText('Published',{exact:true})).toBeVisible();
  const edit=new URL(page.url());
  edit.searchParams.set('lang','es');
  await page.goto(edit.href);
  await expect(page.locator('.language-picker select').first()).toHaveValue('es');
  await expect(link.getByRole('checkbox')).toBeChecked();
});
async function instructorFile(page:Page,lang:string) {
  await page.goto(url+'?lang='+lang);
  const card=page.locator('[data-course=handover]');
  await card.locator('.instructor-resources summary').click();
  const download=page.waitForEvent('download');
  await card.locator('a[href$=".exam.json"]').click();
  const file=await download;
  const name=file.suggestedFilename();
  expect(name).toBe('handover-'+lang+'.exam.json');
  return {name,mimeType:'application/json',buffer:readFileSync(await file.path())};
}

async function importPaper(page:Page,file:Awaited<ReturnType<typeof instructorFile>>) {
  const form=page.locator('.exam-import');
  await form.locator('summary').click();
  const input=form.locator('input[type=file]');
  await input.setInputFiles({...file,buffer:Buffer.from('{"format":"unsupported"}')});
  await expect(page.locator('.course-assessments')).toContainText('Choose a valid single-choice instructor file');
  await expect(form.getByRole('button',{name:'Import draft'})).toHaveCount(0);
  await input.setInputFiles(file);
  const title=JSON.parse(file.buffer.toString()).exam.title;
  await expect(form).toContainText(title);
  await expect(form).toContainText('5 questions');
  await form.getByRole('button',{name:'Import draft'}).click();
  await expect(form.getByRole('status')).toContainText(title);
  const link=page.locator('.assessment-link').filter({hasText:title});
  await expect(link.getByText('Draft',{exact:true})).toBeVisible();
  await expect(link.getByRole('checkbox')).toBeChecked();
  return link;
}

test('sample answer files stay out of learner navigation and import as private draft links',async({page})=>{
  const file=await instructorFile(page,'zh-TW');
  await page.locator('.showcase .language-picker select').selectOption('en');
  await expect(page.locator('[data-course=handover] a[href$=".exam.json"]')).toHaveAttribute('href',/handover-en\.exam\.json$/);
  await page.setViewportSize({width:390,height:844});
  await page.goto(url+'?lang=en&route='+encodeURIComponent(base+'authoring?course=10&action=edit'));
  const link=await importPaper(page,file);
  expect(await page.locator('.exam-import').evaluate(node=>node.scrollWidth<=node.clientWidth)).toBe(true);
  await page.reload();
  await expect(link.getByRole('checkbox')).toBeChecked();
  await page.goto(url);
  await page.locator('.demo-bar select').selectOption('learner');
  await expect(page.locator('.case-grid article')).toHaveCount(4);
  await expect(page.locator('a[href$=".exam.json"]')).toHaveCount(0);
});

test('replacing an open package retires the player without a retry loop or new course credit', async ({page}) => {
  test.setTimeout(120000);
  await login(page);
  const {id} = await post<{id:number}>(page, 'courses/', {title:'Shift records ' + Date.now(), published:true, blocks:[]});
  async function replace(slug:string) {
    const name = slug + '-en.zip';
    const response = await page.request.post('/api/courses/' + id + '/upload/', {
      headers: await csrfHeaders(page),
      multipart: {file: {name, mimeType:'application/zip', buffer:readFileSync(root + 'dist-demo/courses/' + name)}},
    });
    expect(response.ok()).toBeTruthy();
  }
  await replace('handover');
  const entry = '/courses?course=' + id + '&action=learn';
  await page.goto(entry);
  const frame = page.frameLocator('.scorm-frame').frameLocator('#sco');
  await lessons(frame);
  await expect(page.locator('.player-status')).toContainText('Learning progress saved');
  await replace('payments');
  const denied = page.waitForResponse(res => res.url().endsWith('/commit/') && res.status() === 409);
  await frame.locator('.primary').click();
  expect((await (await denied).json()).code).toBe('scorm_superseded');
  const modal = page.locator('.learning-player');
  await expect(modal).toContainText('Close the player and reopen the course');
  await expect(modal.locator('iframe')).toHaveCount(0);
  await expect(modal).not.toContainText('try again shortly');
  await modal.locator('.modal-footer .primary').click();
  await expect(modal).toHaveCount(0);
  const latest = await (await page.request.get('/api/courses/' + id + '/')).json();
  expect(latest.enrollment?.completed_at).toBeFalsy();
  await page.goto(entry);
  await expect(frame.locator('.teaching')).toContainText('Read the bank change separately', {timeout:20000});
  await modal.locator('.modal-footer .primary').click();
  await expect(modal).toHaveCount(0);
});

test('failed skills lead to one targeted chapter each and a resumed review cannot undo credit', async ({page}) => {
  test.setTimeout(120000);
  await page.setViewportSize({width:360,height:800});
  await page.goto(url+'?lang=en');
  const card = page.locator('[data-course="handover"]');
  await expect(card.locator('a[href$=".exam.json"]')).toBeHidden();
  await page.locator('.demo-bar select').selectOption('learner');
  await card.locator('.case-actions .primary').click();
  const frame = page.frameLocator('.scorm-frame');
  const close = page.locator('.learning-player .modal-footer .primary');
  await lessons(frame);
  await complete(frame);
  await close.click();
  const start = async () => {
    await card.locator('.exam-start').click();
    await page.getByRole('dialog').locator('.modal-footer .primary').click();
    await expect(page.locator('.question-paper')).toBeVisible();
    await expect(page.locator('.study-links')).toHaveCount(0);
  };
  await start();
  const sheet = page.locator('.question-paper');
  for (let i=0; i<bank.length; i++) {
    await expect(sheet.getByRole('radio')).toHaveCount(4);
    const prompt = await sheet.innerText();
    const q = bank.find(item => prompt.includes(item.prompt))!;
    // Both handoff communication decisions are taught in chapter 2.
    const wrong = q === bank[2] || q === bank[4];
    await sheet.getByText(q.choices[wrong ? (q.answer+1)%4 : q.answer], {exact:true}).click();
    await sheet.locator('.question-paper-footer .primary').click();
  }
  await page.getByRole('dialog').getByRole('button',{name:'Confirm submission',exact:true}).click();
  await expect(page.locator('.result-score')).toContainText('60');
  const review = page.locator('.study-links a');
  await expect(review).toHaveCount(1);
  await expect(review).toHaveText('Make the next action explicit');
  await review.click();
  await expect(frame.locator('.teaching small')).toContainText('2 / 3');
  await frame.locator('.primary').click();
  await close.click();
  await expect(card.locator('.case-result')).toHaveText('Completed');
  await page.reload();
  await card.getByRole('button',{name:'Resume review'}).click();
  await expect(frame.locator('.teaching small')).toContainText('3 / 3');
  await close.click();
  await expect(card.locator('.exam-start')).toContainText('Retake');
  await start();
  await sitHandoverExam(page);
  await expect(page.locator('.study-links')).toHaveCount(0);
  await page.locator('.demo-bar a').click();
  await expect(card.locator('.exam-result')).toContainText('Passed');
  await expect(card.locator('.case-result')).toHaveText('Completed');
});
