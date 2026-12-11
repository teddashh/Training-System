import { test, expect } from '@playwright/test';
import { registrationActionLayout } from './navigation';

const url = (path: string) => (process.env.E2E_SUBPATH || '') + path;
for (const zone of ['America/Chicago', 'America/New_York', 'Asia/Taipei']) {
  test.describe(zone, () => {
    test.use({ timezoneId: zone, locale: 'en-US' });
    for (const width of [390, 768, 1440]) {
      test(`registration displays venue time and adds the device only when different at ${width}px`, async ({ page }) => {
        await page.setViewportSize({ width, height: 900 });
        const errors: string[] = [], enrollments: Record<string, unknown>[] = [];
        page.on('pageerror', error => errors.push(error.message));
        const sessions = [7, 8].map((day, index) => ({
          id: 81 + index, title: `Session ${index + 1}`, revision: 1, time_zone: 'America/Chicago', location: 'Training room',
          starts_at: `2026-12-0${day}T14:00:00Z`, ends_at: `2026-12-0${day}T17:30:00Z`,
          registration_opens_at: null, registration_closes_at: null, capacity: 30,
          reserved: 0, remaining: 30, cancelled: false, state: 'open', seats_remain: true,
        }));
        const course = { id: 901, title: 'Local-time workshop', description: '', category: 'Training',
          cover: 'scene-learning-workshop', duration_minutes: 210, delivery_mode: 'scheduled', venue: 'onsite',
          requires_approval: false, published: true, release_at: null, sessions, assessments: [],
          server_time: new Date().toISOString(), enrollment: null as null | Record<string, unknown>,
          can_learn: false, can_manage: false, blocks: [], package: null, progress: null, enrolled_count: 0 };
        const user = { id: 1, username: 'learner', display_name: 'Synthetic learner', role: 'learner',
          access: { courses: 'none', exams: 'none', results: 'none', assign: false, invitations: false,
            system_admin: false, people: false, scorm_upload: false, scorm_source: false } };
        await page.route('**/api/**', async route => {
          const request = route.request(), path = new URL(request.url()).pathname;
          let data: unknown = [];
          if (path.endsWith('/auth/session/')) data = { user, entra_enabled: false, languages: ['en'] };
          else if (path.endsWith('/registration/lookup/')) data = { ...course,
            enrollment: course.enrollment ? { status: 'approved', session: (course.enrollment.session as {id: number}).id } : null };
          else if (path.endsWith('/courses/901/enroll/')) {
            const values = request.postDataJSON(); enrollments.push(values);
            course.enrollment = { id: 1, revision: enrollments.length, status: 'approved',
              session: sessions.find(s => s.id === values.session), progress: 0, completed_at: null };
            data = course.enrollment;
          } else if (path.endsWith('/courses/901/')) data = course;
          else if (path.endsWith('/courses/') || path.endsWith('/courses/mine/')) data = [course];
          else if (request.method() !== 'GET') throw new Error(`Unexpected write: ${path}`);
          return route.fulfill({ json: data });
        });
        await page.goto(url('/register#synthetic-zone-test'));
        await expect(page.getByText('Session time is shown first. Your local time appears below only when different.', { exact: true })).toHaveCount(0);
        const card = page.locator('.session-card').first();
        await expect(card.locator('.time-zone-row')).toHaveCount(zone === 'America/Chicago' ? 1 : 2);
        await expect(card.locator('.time-zone-row').first()).toHaveText('Dec 7, 2026, 8:00 AM – 11:30 AM (CST)');
        if (zone === 'America/New_York') await expect(card.locator('.time-zone-row').last()).toHaveText('Dec 7, 2026, 9:00 AM – 12:30 PM (EST)');
        if (zone === 'Asia/Taipei') await expect(card.locator('.time-zone-row').last()).toHaveText('Dec 7, 2026, 10:00 PM – Dec 8, 2026, 1:30 AM (GMT+8)');
        await expect(card).not.toContainText(/Venue time|System time|Central Time|Eastern Time/);
        if (process.env.TIME_ZONE_SCREENSHOTS) await page.locator('.registration-choices').screenshot({path: `${process.env.TIME_ZONE_SCREENSHOTS}/${zone.replace('/', '-')}-${width}.png`});
        expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
        await registrationActionLayout(page);
        // The larger comparison also fits inside the scrollable, signed-in session dialog.
        await page.goto(url('/courses?course=901'));
        await expect(page.getByRole('dialog')).toBeVisible();
        await registrationActionLayout(page);
        await page.goto(url('/register#synthetic-zone-test'));
        await page.getByRole('button', { name: 'Register', exact: true }).click();
        await expect(page.getByRole('status')).toHaveText("You're registered");
        expect(enrollments).toHaveLength(1);
        expect(enrollments[0]).toMatchObject({ session: 81, time_zone: zone });
        await page.goto(url('/courses?course=901'));
        const dialog = page.getByRole('dialog');
        await expect(dialog.getByText('Session time is shown first. Your local time appears below only when different.', { exact: true })).toHaveCount(0);
        await dialog.getByRole('button', { name: 'Switch to this session', exact: true }).click();
        await expect.poll(() => enrollments.length).toBe(2);
        expect(enrollments[1]).toMatchObject({ session: 82, time_zone: zone });
        expect(errors).toEqual([]);
      });
    }
  });
}

for (const width of [390,768,1440]) test(`exam opening and retry without a venue use computer time at ${width}px`, async ({browser}) => {
  const context = await browser.newContext({timezoneId:'Asia/Taipei', locale:'en-US', viewport:{width,height:900}});
  const page=await context.newPage(); const errors:string[]=[];
  page.on('pageerror',e=>errors.push(e.message));
  const common={style:'internal',available_to_me:true,course_links:[],duration_minutes:45,question_count:20,
    pass_score:85,attempts_remaining:2,attempts_used:1,effective_attempt_limit:2,max_attempts:2,
    retry_interval_minutes:0,attempt_reset_minutes:4320,active_attempt_id:null,has_passed:false,
    last_result:{id:'synthetic-result',status:'graded',score:25,passed:false},ends_at:null,
    server_time:'2026-12-01T12:00:00Z',round_awaiting_grading:false};
  const exams=[{...common,id:1,title:'Scheduled assessment',starts_at:'2030-12-09T13:00:00Z',next_attempt_at:null},
    {...common,id:2,title:'Assessment retry',starts_at:null,next_attempt_at:'2030-12-10T14:00:00Z'}];
  await page.route('**/api/**',route=>{
    const req=route.request(), path=new URL(req.url()).pathname;
    if(req.method()!=='GET') throw new Error('Unexpected write');
    const data=path.endsWith('/auth/session/')?{user:{id:1,username:'synthetic',display_name:'Synthetic learner',role:'learner',
      access:{courses:'none',exams:'none',results:'none',assign:false,invitations:false,system_admin:false,people:false,scorm_upload:false,scorm_source:false}},languages:['en']}:
      path.endsWith('/exams/')?exams:[];
    return route.fulfill({json:data});
  });
  try {
    await page.goto((process.env.E2E_BASE_URL || 'http://localhost:5173')+url('/my-exams'));
    const cards=page.locator('.exam-card');await expect(cards).toHaveCount(2);
    for(const card of await cards.all())await expect(card.locator('.time-zone-row')).toHaveCount(1);
    await expect(cards.first()).toContainText('9:00 PM (GMT+8)');
    await expect(cards.last()).toContainText('You may try again at');
    expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
    expect(errors).toEqual([]);
    if(process.env.TIME_ZONE_SCREENSHOTS)await page.locator('main').screenshot({path:`${process.env.TIME_ZONE_SCREENSHOTS}/exams-${width}.png`});
  } finally {await context.close();}
});
