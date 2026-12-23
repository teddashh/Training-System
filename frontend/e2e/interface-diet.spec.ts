import {test, expect, type Page} from '@playwright/test';
import type {Access, Assessment, Course, CourseSession, User} from '../src/types';
import {navigateArea, registrationActionLayout} from './navigation';
const url = (path: string) => (process.env.E2E_SUBPATH || '') + path;
const learner: Access = {courses:'none',exams:'none',results:'none',assign:false,invitations:false,system_admin:false,people:false,scorm_upload:false,scorm_source:false};
const scheduler: Access = {...learner,courses:'own',exams:'own'};
const admin: Access = {...scheduler,courses:'all',exams:'all',results:'all',assign:true,invitations:true,system_admin:true,people:true};
const person = (access: Access): User => ({id:901,username:'synthetic-learner',display_name:'Synthetic Learner',email:'learner@example.test',role:'learner',access,employment:'employee',department:'Synthetic',employee_id:null});
const dashboard = {people:0,courses:0,completion:0,enrollments:0,completed:0,pass_rate:0,average_score:0,graded_count:0,pending:0,employee_count:0,contractor_count:0,days:30,trend:[],departments:[],distribution:[0,0,0,0,0]};
async function mockShell(page: Page, access: Access) {
  await page.route('**/api/**', route => {
    const path = new URL(route.request().url()).pathname;
    const data = path.endsWith('/auth/session/') ? {user:person(access),entra_enabled:false,demo_mode:false} : path.includes('/dashboard/') ? dashboard : [];
    return route.fulfill({json:data});
  });
}
for (const width of [390,768,1440]) {
  test(`areas and My Training landing at ${width}px`, async ({page}) => {
    await page.setViewportSize({width,height:900});
    for (const [access, areas] of [[learner,['My Training']],[scheduler,['My Training','Training','Exams','Reports']],[admin,['My Training','Training','Exams','Reports','People','Settings']]] as const) {
      await page.unroute('**/api/**');
      await mockShell(page,access);
      await page.goto(url('/'));
      await expect(page).toHaveURL(url('/my-training'));
      await expect(page.getByRole('heading',{name:'My Training',exact:true})).toBeVisible();
      await expect(page.locator('.stat-card, .chart-area, .welcome-banner')).toHaveCount(0);
      await expect(page.getByRole('heading', {name:'Upcoming sessions',exact:true})).toHaveCount(0);
      await expect(page.getByRole('heading', {name:'Needs attention',exact:true})).toHaveCount(0);
      const nav = page.getByRole('navigation',{name:'Main navigation',exact:true});
      const toggle = page.getByRole('button', {name:'Open navigation',exact:true});
      if (await toggle.isVisible()) await toggle.click();
      await expect(nav.getByRole('link')).toHaveText([...areas]);
      await expect(nav.getByRole('link',{name:'Home',exact:true})).toHaveCount(0);
      await navigateArea(page,'My Training');
      const tabs=page.locator('.area-tabs');
      const expectedTabs = access.results==='none'?['Training','Exams','Results']:['Training','Exams'];
      await expect(tabs.getByRole('link')).toHaveText(expectedTabs);
      await expect(tabs.getByRole('link',{name:'Training',exact:true})).toHaveAttribute('aria-current','page');
      for(const link of await tabs.getByRole('link').all())expect((await link.boundingBox())!.height).toBeGreaterThanOrEqual(44);
      expect(await tabs.evaluate(node=>node.scrollWidth<=node.clientWidth)).toBe(true);
      expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
      await page.goto(url('/courses'));
      await expect(page.getByRole('heading',{name:access === learner ? 'My Training' : 'Courses',exact:true})).toBeVisible();
      if (access === learner) await expect(page).toHaveURL(url('/my-training'));
      await expect(tabs.getByRole('link')).toHaveText(expectedTabs);
      await expect(tabs.getByRole('link',{name:'Training',exact:true})).toHaveAttribute('aria-current','page');
      if(access===admin){
        await navigateArea(page,'Reports');
        await expect(page.getByRole('heading',{name:'Training overview',exact:true})).toBeVisible();
        await expect(page.locator('.stat-card')).toHaveCount(4);
        await expect(page.locator('.area-tabs').getByRole('link').first()).toHaveText('Overview');
      }
      if(access===scheduler){
        await navigateArea(page,'Reports');
        await expect(page.getByRole('heading',{name:'Training overview',exact:true})).toBeVisible();
        await expect(page.locator('.stat-card')).toHaveCount(4);
        await expect(page.locator('.area-tabs')).toHaveCount(0);
      }
      if(access===admin){
        await navigateArea(page,'Training','Assignments');
        await expect(page).toHaveURL(new RegExp('/assignments$'));
        await expect(nav.getByRole('link',{name:'Training',exact:true})).toHaveAttribute('aria-current','page');
      }
    }
  });
}
function session(id:number):CourseSession {
  const start=Date.now()+id*86400000;
  return {id,title:`Synthetic session ${id}`,revision:1,location:'Synthetic room',registration_opens_at:null,registration_closes_at:new Date(start).toISOString(),starts_at:new Date(start).toISOString(),ends_at:new Date(start+3600000).toISOString(),capacity:10,reserved:7,remaining:3,cancelled:false,state:'open'};
}
// Reuse the registration fixture for layout and returning-participant journeys.
async function mockRegistration(page: Page, options: {
  closed?: boolean; signedIn?: boolean; selected?: number | null; sso?: 'google' | 'microsoft';
} = {}) {
  const state = {signedIn: options.signedIn ?? false, selected: options.selected ?? null,
    revision: options.selected ? 1 : 0, refused: false, posts: [] as string[]};
  const sessions=[session(1),session(2),{...session(3),state:'upcoming' as const,registration_opens_at:new Date(Date.now()+86400000).toISOString()}];
  if (options.closed) for (const row of sessions) {
    row.registration_opens_at = null;
    row.registration_closes_at = new Date(Date.now() - 86400000).toISOString();
    row.state = 'closed';
  }
  const course:Course={id:901,title:'Synthetic training',description:'A short synthetic description.',category:'Synthetic',cover:'learning-skills',duration_minutes:180,delivery_mode:'scheduled',venue:'onsite',requires_approval:false,published:true,release_at:null,sessions,assessments:[],server_time:new Date().toISOString(),enrollment:null,can_learn:false,can_manage:false,blocks:[],package:null,progress:null,enrolled_count:0};
  const enrollment=()=>state.selected?{id:900,status:'approved',session:sessions.find(s=>s.id===state.selected),revision:state.revision,completed_at:null}:null;
  await page.route('**/api/**',async route=>{
    const path=new URL(route.request().url()).pathname;
    let data:unknown=[];
    if(path.endsWith('/auth/session/'))data={user:state.signedIn?person(learner):null,
      entra_enabled:options.sso==='microsoft',sign_in:{password:true,google:options.sso==='google'},email_enabled:true,languages:['en']};
    else if(path.endsWith('/auth/login/') || path.endsWith('/auth/email/verify/')) {
      state.signedIn=true; data={user:person(learner)};
    } else if(path.endsWith('/auth/email/request/'))data={ok:true};
    else if(path.endsWith('/auth/entra/') || path.endsWith('/auth/google/start/')) {
      // Model a successful provider callback's return to the application root.
      state.signedIn=true;
      return route.fulfill({status:302,headers:{location:url('/')}});
    }
    else if(path.endsWith('/registration/lookup/'))data={
      id:course.id,title:course.title,description:course.description,category:course.category,cover:course.cover,
      duration_minutes:course.duration_minutes,delivery_mode:course.delivery_mode,venue:course.venue,requires_approval:course.requires_approval,
      sessions:sessions.filter(s=>!options.closed || (state.signedIn && state.selected===s.id)).map(s=>({id:s.id,title:s.title,starts_at:s.starts_at,ends_at:s.ends_at,location:s.location,state:s.state,seats_remain:true,
        seats_left:s.id===1?3:null,...(s.state==='upcoming'?{registration_opens_at:s.registration_opens_at}:{})})),
      ...(state.signedIn?{enrollment:state.selected?{status:'approved',session:state.selected}:null}:{})};
    else if(path.endsWith('/enroll/')){
      state.posts.push(path);
      if(state.refused)return route.fulfill({status:409,json:{detail:'Synthetic session is full.'}});
      state.selected=route.request().postDataJSON().session;state.revision++;data=enrollment();
    }else if(path.endsWith('/courses/901/'))data={...course,enrollment:enrollment()};
    else if(path.endsWith('/courses/') || path.endsWith('/courses/mine/'))data=[{...course,enrollment:enrollment()}];
    return route.fulfill({json:data});
  });
  return {course, state, enrollment};
}
for (const width of [390,768,1440]) test(`registration stays in place at ${width}px`,async({page})=>{
  await page.setViewportSize({width,height:900});
  const {course,state}=await mockRegistration(page);
  await page.goto(url('/register#synthetic-registration'));
  await expect(page.getByRole('heading',{level:1})).toHaveText(course.title);
  await expect(page.locator('.guest-brand, .course-intro-facts')).toHaveCount(0);
  await expect(page.getByRole('radio').first()).toBeChecked();
  await expect(page.getByText('3 seats left',{exact:true})).toHaveCount(1);
  await expect(page.locator('.session-card').last()).toContainText('Opens ');
  await expect(page.getByRole('radio').last()).toBeDisabled();
  expect((await page.locator('.course-cover').boundingBox())!.height).toBeLessThanOrEqual(260);
  await registrationActionLayout(page);
  const returning = page.getByRole('link',{name:'Already registered? Sign in',exact:true});
  await expect(page.getByRole('button',{name:'Register',exact:true})).toBeEnabled();
  await expect(returning).toBeVisible();
  await expect(returning).toHaveAttribute('href',url('/my-training'));
  await page.getByRole('button',{name:'Register',exact:true}).click();
  await expect(page.getByRole('heading',{name:'Sign in to register',exact:true})).toBeVisible();
  await expect(returning).toHaveCount(0);
  state.signedIn=true;
  await page.reload();
  await expect(page.getByRole('heading',{level:1})).toHaveText(course.title);
  await expect(returning).toHaveCount(0);
  await page.getByRole('button',{name:'Register',exact:true}).click();
  await expect(page.getByRole('status')).toContainText("You're registered");
  await expect(returning).toHaveCount(0);
  await expect(page.locator('.session-card.is-reserved')).toContainText('Synthetic session 1');
  await expect(page.locator('.session-card.is-reserved').getByRole('button',{name:'Add to calendar'})).toBeVisible();
  state.refused=true;
  await page.getByRole('button',{name:'Switch to this session',exact:true}).click();
  await expect(page.getByRole('alert')).toContainText('Synthetic session is full.');
  await expect(page.locator('.session-card.is-reserved')).toContainText('Synthetic session 1');
  state.refused=false;
  await page.getByRole('button',{name:'Switch to this session',exact:true}).click();
  await expect(page.locator('.session-card.is-reserved')).toContainText('Synthetic session 2');
  expect(state.posts).toHaveLength(3);
  expect(state.posts.every(path=>path.endsWith('/enroll/'))).toBe(true);
  await expect(page.getByRole('link',{name:'Go to My Training'})).toHaveAttribute('href',url('/my-training'));
  await expect(page).toHaveURL(/\/register#synthetic-registration$/);
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
});

for (const method of ['password', 'email', 'google', 'microsoft'] as const) {
  for (const storedChoice of [false, true]) test(`closed registration returns to My Training with ${method}${storedChoice ? ' and an abandoned session choice' : ''}`, async ({page}) => {
    await page.setViewportSize({width:390,height:844});
    const {course,state,enrollment} = await mockRegistration(page, {
      closed:true,selected:1,sso:method==='google' || method==='microsoft' ? method : undefined,
    });
    const before = enrollment();
    const enrollRequests: string[] = [];
    page.on('request', request => {
      if (new URL(request.url()).pathname.endsWith('/enroll/')) enrollRequests.push(request.method());
    });
    await page.goto(url('/register#synthetic-registration'));
    await expect(page.getByRole('heading',{level:1})).toHaveText(course.title);
    await expect(page.getByText('No sessions available.',{exact:true})).toBeVisible();
    const register = page.getByRole('button',{name:'Register',exact:true});
    await expect(register).toBeDisabled();
    const returning = page.getByRole('link',{name:'Already registered? Sign in',exact:true});
    await expect(returning).toBeVisible();
    await expect(returning).toHaveAttribute('href',url('/my-training'));
    const buttonBounds = (await register.boundingBox())!, linkBounds = (await returning.boundingBox())!;
    expect(linkBounds.y).toBeGreaterThanOrEqual(buttonBounds.y + buttonBounds.height);
    expect(linkBounds.height).toBeGreaterThanOrEqual(44);
    expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
    if (storedChoice) await page.evaluate(id => sessionStorage.setItem('training-registration', JSON.stringify({
      kind:'course',id:String(id),choice:true,session:2,time:Date.now(),
    })), course.id);
    await returning.focus();
    await page.keyboard.press('Shift+Tab');
    await page.keyboard.press('Tab');
    await expect(returning).toBeFocused();
    await page.keyboard.press('Enter');
    await expect(page).toHaveURL(url('/my-training'));
    await expect(page.getByRole('heading',{name:'Sign in',exact:true})).toBeVisible();
    expect(await page.evaluate(()=>sessionStorage.getItem('training-registration'))).toBeNull();
    if (method==='google' || method==='microsoft') {
      const sso = page.getByRole('link',{name:method==='google' ? 'Sign in with Google' : 'Sign in with Microsoft',exact:true});
      await expect(sso).toHaveAttribute('href',url(method==='google' ? '/api/auth/google/start/' : '/api/auth/entra/'));
      await sso.click();
    } else {
      if (method==='email') {
        await page.getByRole('button',{name:'Email verification code',exact:true}).click();
        await page.getByLabel('Email',{exact:true}).fill('learner@example.test');
        await page.getByRole('button',{name:'Send sign-in code',exact:true}).click();
        await page.getByLabel('Six-digit verification code',{exact:true}).fill('123456');
      } else {
        await page.getByLabel('Email, username or employee ID',{exact:true}).fill('synthetic-learner');
        await page.getByLabel('Password',{exact:true}).fill('Synthetic-Harbor-77!');
      }
      await page.getByRole('button',{name:'Sign in to workspace',exact:true}).click();
    }
    await expect(page).toHaveURL(url('/my-training'));
    await expect(page.getByRole('heading',{name:'My Training',exact:true})).toBeVisible();
    const card = page.locator('.course-card').filter({has:page.getByRole('heading',{name:course.title,exact:true})});
    await expect(card).toBeVisible();
    await expect(card).toContainText('Synthetic session 1');
    expect(await page.evaluate(async path => (await (await fetch(path)).json()).enrollment,
      url(`/api/courses/${course.id}/`))).toEqual(before);
    expect(state.selected).toBe(1);
    expect(state.revision).toBe(1);
    expect(enrollRequests).toEqual([]);
    expect(state.posts).toEqual([]);
  });
}

test('returning participant can sign in when session storage is unavailable', async ({page}) => {
  const {course,state} = await mockRegistration(page,{closed:true,selected:1});
  await page.addInitScript(() => Object.defineProperty(window,'sessionStorage',{
    get() {throw new DOMException('Storage unavailable','SecurityError');},
  }));
  const errors: string[] = [];
  page.on('pageerror',error=>errors.push(error.message));
  await page.goto(url('/register#synthetic-registration'));
  await page.getByRole('link',{name:'Already registered? Sign in',exact:true}).click();
  await expect(page.getByRole('heading',{name:'Sign in',exact:true})).toBeVisible();
  await page.getByLabel('Email, username or employee ID',{exact:true}).fill('synthetic-learner');
  await page.getByLabel('Password',{exact:true}).fill('Synthetic-Harbor-77!');
  await page.getByRole('button',{name:'Sign in to workspace',exact:true}).click();
  await expect(page).toHaveURL(url('/my-training'));
  await expect(page.locator('.course-card').getByRole('heading',{name:course.title,exact:true})).toBeVisible();
  expect(state.selected).toBe(1);
  expect(state.revision).toBe(1);
  expect(state.posts).toEqual([]);
  expect(errors).toEqual([]);
});

function managedCourse(id: number, sessions: CourseSession[], canManage = true): Course {
  return {id,title:`Synthetic training ${id}`,description:'',category:'',cover:'learning-skills',duration_minutes:60,
    delivery_mode:'scheduled',venue:'onsite',requires_approval:true,published:true,release_at:null,sessions,
    assessments:[],server_time:new Date().toISOString(),enrollment:null,can_learn:false,can_manage:canManage,
    blocks:[],package:null,progress:null,enrolled_count:0};
}
test('My Training uses one ordered grid without a session time caption', async ({page}) => {
  await mockShell(page, learner);
  const own = session(1);
  const enrollment: NonNullable<Course['enrollment']> = {id: 1, status: 'approved', session: own, completed_at: null,
    effective_attendance: '', attended_at: null, attendance_marked_at: null, revision: 1,
    request_note: '', requested_at: null, review_note: '', reviewed_at: null, progress: 0};
  const upcoming = {...managedCourse(901, [own], false), title: 'Zulu upcoming training',
    enrollment};
  const past = {...session(2), starts_at: new Date(Date.now() - 7200000).toISOString(), ends_at: new Date(Date.now() - 3600000).toISOString()};
  const completed = {...managedCourse(902, [past], false), title: 'Alpha completed training', progress: 100,
    enrollment: {...enrollment, id: 2, session: past, completed_at: past.ends_at, progress: 100}};
  let rows = [completed, upcoming];
  await page.route('**/api/courses/mine/', route => route.fulfill({json: rows}));
  await page.goto(url('/my-training'));
  const caption = page.getByText('Session time is shown first. Your local time appears below only when different.', {exact: true});
  const grid = page.locator('.course-grid');
  await expect(grid).toHaveCount(1);
  await expect(grid.getByRole('heading', {level: 2})).toHaveText([upcoming.title, completed.title]);
  for (const name of ['Upcoming sessions', 'In progress', 'Course in progress', 'Completed'])
    await expect(page.getByRole('heading', {name, exact: true})).toHaveCount(0);
  await expect(caption).toHaveCount(0);
  await expect(grid.locator('.course-card').last().locator('.badge')).toHaveText('Completed');
  for (const width of [390, 768, 1440]) {
    await page.setViewportSize({width, height: 900});
    const heading = page.locator('.page-heading');
    const headingGap = await heading.evaluate(el => parseFloat(getComputedStyle(el).marginBottom));
    expect((await grid.boundingBox())!.y - ((await heading.boundingBox())!.y + (await heading.boundingBox())!.height)).toBeCloseTo(headingGap, 0);
  }
  rows = [{...completed, sessions: [], enrollment: {...completed.enrollment!, session: null}}];
  await page.reload();
  await expect(grid.getByRole('heading', {level: 2})).toHaveText([completed.title]);
  await expect(caption).toHaveCount(0);
  const heading = page.locator('.page-heading');
  const headingGap = await heading.evaluate(el => parseFloat(getComputedStyle(el).marginBottom));
  expect((await grid.boundingBox())!.y - ((await heading.boundingBox())!.y + (await heading.boundingBox())!.height)).toBeCloseTo(headingGap, 0);
});

test('a course manager without results has Reports Overview and its filters', async ({page}) => {
  await mockShell(page, scheduler);
  await page.goto(url('/my-training'));
  await navigateArea(page,'Reports');
  await expect(page).toHaveURL(url('/reports'));
  await expect(page.getByRole('heading',{name:'Training overview',exact:true})).toBeVisible();
  await expect(page.locator('.area-tabs')).toHaveCount(0);
  await page.getByLabel('Reporting period').selectOption('7');
  await expect(page.getByRole('heading',{name:'Score distribution',exact:true})).toBeVisible();
});

test('manager exams combine drafts and published rows with one visible action',async({page})=>{
  await mockShell(page,admin);
  const exams=Array.from({length:9},(_,i)=>({id:i+1,title:`Synthetic exam ${i+1}`,description:'Synthetic instructions.',
    published:i>0,can_manage:true,can_view_results:true,available_to_me:true,question_count:2,courses:[],course_links:[],
    audience:'all',starts_at:null,ends_at:i===2?'2020-01-01T00:00:00Z':null,active_attempt_id:null,last_result:null,
    attempts_remaining:2,effective_attempt_limit:2,max_attempts:2,attempts_used:0,duration_minutes:30,pass_score:70,
    server_time:new Date().toISOString()}));
  let rows=exams;
  await page.route('**/api/exams/',route=>route.fulfill({json:rows}));
  await page.goto(url('/exams?view=library'));
  await expect(page.locator('.exam-card')).toHaveCount(9);
  await expect(page.getByRole('button',{name:'New exam',exact:true})).toBeVisible();
  await expect(page.locator('main .btn.primary')).toHaveCount(1);
  await expect(page.locator('.summary-strip, main .tabs')).toHaveCount(0);
  await expect(page.getByRole('button',{name:'Start / resume',exact:true})).toHaveCount(0);
  await expect(page.getByLabel('Search exams')).toBeVisible();
  await expect(page.locator('.exam-card').first()).toContainText('Draft');
  const published=page.locator('.exam-card').nth(1);
  await expect(published.locator('.badge')).toHaveCount(0);
  await expect(published.getByRole('button')).toHaveText(['Edit']);
  await expect(page.locator('.exam-card').nth(2)).toContainText('Assessment closed');
  await published.locator('summary').click();
  await expect(published.getByRole('button')).toHaveText(['Edit','Export exam','Safe Exam Browser','Duplicate','Version history','Preview exam','Live exam monitor','Individual attempt limits','Invite guest','Delete exam']);
  await page.keyboard.press('Escape');
  await expect(published.locator('summary')).toBeFocused();
  await expect(published.getByRole('button')).toHaveText(['Edit']);
  await page.getByLabel('Search exams').fill('exam 9');
  await expect(page.locator('.exam-card')).toHaveCount(1);
  rows=exams.slice(0,8);
  await page.reload();
  await expect(page.locator('.exam-card')).toHaveCount(8);
  await expect(page.getByLabel('Search exams')).toHaveCount(0);
});

for (const width of [390,1440]) test(`learner course links use session dialogs over My Training at ${width}px`,async({page})=>{
  await page.setViewportSize({width,height:900});
  await mockShell(page,learner);
  const course = {...managedCourse(901,[session(1)],false),requires_approval:false};
  await page.route('**/api/courses/',route=>route.fulfill({json:[course,{...course,id:902,title:'Synthetic hidden training',published:false}]}));
  await page.route('**/api/courses/901/',route=>route.fulfill({json:course}));
  await page.goto(url('/courses'));
  await expect(page).toHaveURL(url('/my-training'));
  for (const suffix of ['', '&action=register', '&action=learn']) {
    await page.goto(url(`/courses?course=901${suffix}`));
    const dialog=page.getByRole('dialog',{name:'Choose a session',exact:true});
    await expect(dialog).toBeVisible();
    await expect(page.getByRole('heading',{name:'My Training',exact:true})).toBeVisible();
    await expect(page.getByRole('heading',{name:'Courses',exact:true})).toHaveCount(0);
    await expect(page.getByLabel('Search courses',{exact:true})).toHaveCount(0);
    await dialog.getByRole('button',{name:'Close',exact:true}).first().click();
    await expect(page).toHaveURL(url('/my-training'));
  }
  await page.getByLabel('Search everything',{exact:true}).fill(course.title);
  await page.locator('.search-results').getByRole('button').filter({hasText:course.title}).click();
  await expect(page.getByRole('dialog',{name:'Choose a session',exact:true})).toBeVisible();
  await expect(page.getByRole('heading',{name:'My Training',exact:true})).toBeVisible();
  await expect(page.getByLabel('Search courses',{exact:true})).toHaveCount(0);
  await page.getByRole('dialog').getByRole('button',{name:'Close',exact:true}).first().click();
  await expect(page).toHaveURL(url('/my-training'));
  await page.goto(url('/courses?course=901&from=assignments'));
  await page.getByRole('dialog').getByRole('button',{name:'Close',exact:true}).first().click();
  await expect(page).toHaveURL(url('/assignments'));
  for(const id of [999,902]) {
    await page.goto(url(`/courses?course=${id}`));
    await expect(page).toHaveURL(url('/my-training'));
  }
});

test('sign-in lands a learner on My Training',async({page})=>{
  let signedIn=false;
  await page.route('**/api/**',route=>{
    const path=new URL(route.request().url()).pathname;
    if(path.endsWith('/auth/login/')) { signedIn=true; return route.fulfill({json:{user:person(learner)}}); }
    return route.fulfill({json:path.endsWith('/auth/session/')?{user:signedIn?person(learner):null,entra_enabled:false}:[]});
  });
  await page.goto(url('/'));
  await page.getByLabel('Email, username or employee ID').fill('synthetic-learner');
  await page.getByLabel('Password',{exact:true}).fill('synthetic-test-password');
  await page.getByRole('button',{name:'Sign in to workspace',exact:true}).click();
  await expect(page).toHaveURL(url('/my-training'));
  await expect(page.getByRole('heading',{name:'My Training',exact:true})).toBeVisible();
});

for (const access of [learner,admin]) test(`Results ${access === learner ? 'personal table' : 'management controls'}`,async({page})=>{
  await page.setViewportSize({width:access===learner?390:1440,height:900});
  await mockShell(page,access);
  const requests: string[]=[];
  let pages=1, empty=false;
  await page.route('**/api/results/**',route=>{
    const query=new URL(route.request().url()).searchParams;
    requests.push(query.toString());
    return route.fulfill({json:{count:pages===1?1:26,page:Number(query.get('page')||1),pages,page_size:25,
      summary:{average_score:80,pending:0},results:empty?[]:[{id:'synthetic-result',person:'Hidden Participant',department:'Synthetic',exam:'Synthetic exam',number:1,score:80,passed:true,status:'graded',submitted_at:'2026-11-17T12:00:00Z',can_view_results:true}]}});
  });
  await page.goto(url('/results?status=pending_review'));
  await expect(page.getByRole('heading',{name:'Results',exact:true})).toBeVisible();
  const headers=page.locator('.results-table th');
  await expect(headers).toHaveText(access===learner?['Exam title','Attempt number','Result','Status','Submitted at','Actions']:['Participant','Exam title','Attempt number','Result','Status','Submitted at','Actions']);
  await expect(page.locator('.results-table tbody')).toContainText('Synthetic exam');
  if(access===learner) {
    await expect(page.getByText('Hidden Participant',{exact:true})).toHaveCount(0);
    await expect(page.locator('.summary-strip, main .tabs, .report-filters, .notice, .table-footer')).toHaveCount(0);
    await expect(page.getByLabel('Search results')).toHaveCount(0);
    await expect(page.getByRole('link',{name:'Export results CSV'})).toHaveCount(0);
    expect(requests.every(query=>query==='page=1&page_size=25')).toBe(true);
    const panel=page.locator('.results-table.personal');
    const firstRow=panel.locator('tbody tr').first();
    for(const width of [1440,768,390]) {
      await page.setViewportSize({width,height:900});
      await expect(firstRow).toHaveCSS('display',width===390?'grid':'table-row');
      if(width!==390) {
        await expect(panel.locator('thead')).toHaveCSS('position','static');
        for(const header of await headers.all()) await expect(header).toBeVisible();
        const cells=firstRow.locator('td');
        await expect(cells).toHaveCount(6);
        const tops=await cells.evaluateAll(nodes=>nodes.map(node=>node.getBoundingClientRect().top));
        expect(Math.max(...tops)-Math.min(...tops)).toBeLessThanOrEqual(3);
      } else {
        await expect(panel.locator('thead')).toHaveCSS('position','absolute');
        const tops=await firstRow.locator('td').evaluateAll(nodes=>nodes.map(node=>node.getBoundingClientRect().top));
        for(let i=1;i<tops.length;i++) expect(tops[i]).toBeGreaterThan(tops[i-1]);
      }
      const score=firstRow.locator('.results-score');
      await expect(score).toHaveText('80 / 100');
      expect(await score.evaluate(node=>{
        const range=document.createRange();
        range.selectNodeContents(node);
        return range.getClientRects().length;
      })).toBe(1);
      expect(await panel.locator('.table-scroll').evaluate(node=>node.scrollWidth<=node.clientWidth)).toBe(true);
      expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
    }
    pages=2;
    await page.reload();
    await expect(page.getByRole('button',{name:'Next page',exact:true})).toBeEnabled();
    await page.getByRole('button',{name:'Next page',exact:true}).click();
    await expect.poll(()=>requests.at(-1)).toBe('page=2&page_size=25');
    await expect(page.getByRole('button',{name:'Previous page',exact:true})).toBeEnabled();
    await expect(page.locator('.table-footer')).not.toContainText('Total');
    empty=true; pages=1;
    await page.reload();
    await expect(page.getByText('No results yet',{exact:true})).toBeVisible();
    await expect(page.locator('.table-footer')).toHaveCount(0);
  } else {
    await expect(page.locator('.results-summary')).toBeVisible();
    await expect(page.getByLabel('Search results')).toBeVisible();
    await expect(page.getByLabel('Filter by exam')).toBeVisible();
    await expect(page.getByRole('button',{name:'Awaiting manual review',exact:true})).toBeVisible();
    await expect(page.getByRole('link',{name:'Export results CSV'})).toBeVisible();
    expect(requests.every(query=>new URLSearchParams(query).get('status')==='pending_review')).toBe(true);
  }
});

for (const attendance of ['', 'absent'] as const) test(`My Training refreshes once at the own session end (${attendance || 'unmarked'})`, async({page})=>{
  const now=Date.now();
  await page.clock.install({time:new Date(now)});
  await mockShell(page,learner);
  const own={...session(1),starts_at:new Date(now-1000).toISOString(),ends_at:new Date(now+30000).toISOString(),state:'in_progress' as const};
  const course={...managedCourse(901,[own],false),requires_approval:false,server_time:new Date(now).toISOString()};
  let ended=false, reads=0;
  await page.route('**/api/courses/',route=>route.fulfill({json:[course]}));
  await page.route('**/api/courses/mine/',route=>{
    reads++;
    const completed=ended && attendance!== 'absent';
    return route.fulfill({json:[{...course,server_time:new Date(now+(ended?30001:0)).toISOString(),progress:completed?100:0,
      enrollment:{id:1,status:'approved',session:own,revision:1,...(attendance?{attendance}:{}),completed_at:completed?own.ends_at:null}}]});
  });
  await page.goto(url('/my-training'));
  const card=page.locator('.course-card');
  await expect(card.locator('.badge')).toHaveText('In progress');
  const before=reads;
  ended=true;
  await page.clock.runFor(30001);
  await expect(card.locator('.badge')).toHaveText(attendance==='absent'?'Absent':'Completed');
  expect(reads-before).toBe(1);
  if(attendance==='absent') await expect(card.getByRole('button',{name:'Choose another session',exact:true})).toBeVisible();
  await page.clock.runFor(60000);
  expect(reads-before).toBe(1);
});


test('repeated course quizzes share pending rules and reload them on a new page', async ({page}) => {
  await mockShell(page, learner);
  const assessment: Assessment = {
    id: 920, title: 'Synthetic shared rules quiz', published: true, can_manage: false, available_to_me: true,
    audience: 'course', style: 'standard', starts_at: null, ends_at: null, active_attempt_id: null,
    last_result: null, has_passed: false, attempts_remaining: 2, next_attempt_at: null,
    release: 'immediate', gated: false, gateable: false, allow_before_session_end: true,
    question_count: 1, other_courses: 3, window_state: 'open',
  };
  const rows = Array.from({length: 4}, (_, index) => ({
    ...managedCourse(921 + index, [], false), assessments: [assessment],
  }));
  let courseReads = 0, ruleReads = 0;
  let release = () => {};
  const pending = new Promise<void>(resolve => { release = resolve; });
  await page.route('**/api/courses/mine/', route => {
    courseReads++;
    return route.fulfill({json: rows});
  });
  await page.route('**/api/exams/920/', async route => {
    ruleReads++;
    await pending;
    return route.fulfill({json: {...assessment, duration_minutes: 30, effective_attempt_limit: 2,
      retry_interval_minutes: 0, attempt_reset_minutes: 0}});
  });
  try {
    await page.goto(url('/my-training'));
    await expect(page.locator('.assessment-summary')).toHaveCount(rows.length);
    await expect.poll(() => ruleReads).toBeGreaterThan(0);
    release();
    await expect(page.locator('.quiz-retry-policy')).toHaveCount(rows.length);
    await page.waitForLoadState('networkidle');
    // StrictMode and session confirmation may mount the page more than once.
    expect(ruleReads).toBeLessThanOrEqual(courseReads);
    const previousRules = ruleReads, previousCourses = courseReads;
    await page.locator('.area-tabs').getByRole('link', {name: 'Exams', exact: true}).click();
    await expect(page.getByRole('heading', {name: 'My Exams', exact: true})).toBeVisible();
    await page.locator('.area-tabs').getByRole('link', {name: 'Training', exact: true}).click();
    await expect(page.locator('.quiz-retry-policy')).toHaveCount(rows.length);
    await page.waitForLoadState('networkidle');
    expect(ruleReads).toBeGreaterThan(previousRules);
    expect(ruleReads - previousRules).toBeLessThanOrEqual(courseReads - previousCourses);
  } finally {
    release();
  }
});
