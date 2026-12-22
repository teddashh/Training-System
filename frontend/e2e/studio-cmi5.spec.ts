import { readFile } from 'node:fs/promises';
import { expect, test } from '@playwright/test';
import { login } from './exam-helpers';
import { examples, inspectionProject, JSZip } from './studio-project';

type Statement = {
  id: string;
  actor: { mbox: string };
  context: { registration: string };
  object: { id: string };
  verb: { id: string };
  result?: { score?: { scaled: number }; success?: boolean };
};

test('Studio checks accessibility before exporting cmi5 and the player reports the learner result', async ({ page }) => {
  test.setTimeout(90_000);
  await page.setViewportSize({ width: 1440, height: 900 });
  await login(page);
  await page.goto((process.env.E2E_SUBPATH || '') + '/studio/#/app');

  // Only the non-decorative image should require a description.
  const source = await inspectionProject(page, 'Receiving');
  const zip = await JSZip.loadAsync(source.buffer);
  const project = JSON.parse(await zip.file('project.json')!.async('string'));
  project.settings.navigation = 'free';
  project.lessons = [{
    id: 'check', title: 'Tag control', status: 'published', unitId: 'unit',
    blocks: [
      { id: 'warning', type: 'image', data: { ...examples.image, alt: '' }, settings: {} },
      { id: 'banner', type: 'image', data: { ...examples.image, decorative: true }, settings: {} },
      { id: 'quiz', type: 'quiz', data: { ...examples.quiz, questions: [examples.quiz.questions[0]] }, settings: {} },
    ],
  }];
  zip.file('project.json', JSON.stringify(project));
  await page.locator('input[type=file][accept*=".zip"]').setInputFiles({
    ...source, buffer: await zip.generateAsync({ type: 'nodebuffer' }),
  });
  await page.getByRole('button', { name: 'Export to SCORM' }).click();
  await page.getByRole('menuitem', { name: 'cmi5 (xAPI)' }).click();
  const check = page.getByRole('dialog', { name: 'Check before exporting' });
  await expect(check.getByText(/Image has no alt text/)).toHaveCount(1);
  const downloading = page.waitForEvent('download');
  await check.getByRole('button', { name: 'Export anyway' }).click();
  const download = await downloading;
  expect(download.suggestedFilename()).toMatch(/-cmi5\.zip$/);
  const course = await JSZip.loadAsync(await readFile(await download.path()));
  const manifest = await course.file('cmi5.xml')!.async('string');
  const au = await page.evaluate(xml => {
    const parsed = new DOMParser().parseFromString(xml, 'application/xml');
    const unit = parsed.querySelector('au')!;
    return { activityId: unit.getAttribute('id')!, url: unit.querySelector('url')!.textContent,
      moveOn: unit.getAttribute('moveOn'), mastery: unit.getAttribute('masteryScore') };
  }, manifest);
  expect(au).toMatchObject({ url: 'index.html', moveOn: 'CompletedAndPassed', mastery: '1.00' });
  expect(au.activityId).toMatch(/\/dock\/au$/);

  // Serve the exact exported bytes and emulate the LMS and learning record
  // store at a reserved browser origin. No external endpoint or user data.
  const origin = 'https://receiver.test';
  const actor = { objectType: 'Agent', mbox: 'mailto:inspector@example.test' };
  const registration = crypto.randomUUID();
  const launch = new URLSearchParams({ endpoint: origin + '/xapi/', fetch: origin + '/launch',
    activityId: au.activityId, actor: JSON.stringify(actor), registration });
  const statements: Statement[] = [];
  let launches = 0;
  let saved = '';
  await page.route(origin + '/**', async route => {
    const request = route.request();
    const { pathname, searchParams } = new URL(request.url());
    if (pathname === '/launch' && request.method() === 'POST') {
      launches++;
      return route.fulfill({ json: { 'auth-token': 'fixture' } });
    }
    if (pathname === '/done') return route.fulfill({ contentType: 'text/html', body: '<p>Result received</p>' });
    if (pathname.startsWith('/xapi/')) {
      if (request.headers().authorization !== 'Basic fixture' || request.headers()['x-experience-api-version'] !== '1.0.3') {
        return route.fulfill({ status: 401 });
      }
      if (pathname === '/xapi/statements' && request.method() === 'POST') {
        const batch: Statement[] = [request.postDataJSON()].flat();
        statements.push(...batch);
        return route.fulfill({ json: batch.map(item => item.id) });
      }
      if (pathname === '/xapi/activities/state' && searchParams.get('registration') === registration) {
        if (searchParams.get('stateId') === 'LMS.LaunchData') {
          return route.fulfill({ json: { launchMode: 'Normal', masteryScore: 1, returnURL: origin + '/done' } });
        }
        if (searchParams.get('stateId') === 'suspendData' && request.method() === 'PUT') {
          saved = request.postData() || '';
          return route.fulfill({ status: 204 });
        }
      }
      return route.fulfill({ status: 404 });
    }
    const file = course.file(pathname.slice(1));
    if (!file) return route.fulfill({ status: 404 });
    const contentType = pathname.endsWith('.js') ? 'text/javascript' : pathname.endsWith('.css') ? 'text/css'
      : pathname.endsWith('.png') ? 'image/png' : 'text/html';
    return route.fulfill({ contentType, body: await file.async('nodebuffer') });
  });
  await page.goto(origin + '/' + au.url + '?' + launch);
  await expect(page.locator('.lesson-title')).toHaveText('Tag control');
  await expect(page.locator('[data-block="banner"] img')).toHaveAttribute('alt', '');
  const settings = page.getByRole('button', { name: 'Accessibility settings' });
  await settings.press('Enter');
  await page.getByRole('checkbox', { name: 'High contrast' }).check();
  await page.getByRole('checkbox', { name: 'Reduce motion' }).check();
  await expect(page.locator('html')).toHaveAttribute('data-a11y-contrast', 'on');
  await expect(page.locator('html')).toHaveAttribute('data-a11y-motion', 'reduce');
  await page.keyboard.press('Escape');
  await expect(settings).toBeFocused();

  await page.getByRole('radio', { name: 'Inspector' }).check();
  await page.getByRole('button', { name: /Submit/ }).click();
  await page.locator('#advance-btn').click();
  await expect(page.locator('.finish-score')).toContainText('100%');
  await page.getByRole('button', { name: 'Exit course' }).click();
  await expect(page).toHaveURL(origin + '/done');
  expect(launches).toBe(1);
  expect(saved).not.toBe('');
  const verbs = statements.map(s => s.verb.id.split('/').pop());
  expect(verbs[0]).toBe('initialized');
  expect(verbs.at(-1)).toBe('terminated');
  expect(verbs).toContain('answered');
  // The quiz objective and the assignable unit each report a pass.
  const unitResults = statements.filter(s => s.object.id === au.activityId);
  const passed = unitResults.filter(s => s.verb.id.endsWith('/passed'));
  expect(unitResults.filter(s => s.verb.id.endsWith('/completed'))).toHaveLength(1);
  expect(passed).toHaveLength(1);
  expect(passed[0].result).toMatchObject({ success: true, score: { scaled: 1 } });
  expect(statements.some(s => s.object.id.startsWith(au.activityId + '/objectives/') &&
    s.verb.id.endsWith('/passed') && s.result?.score?.scaled === 1)).toBe(true);
  for (const statement of statements) {
    expect(statement.actor).toEqual(actor);
    expect(statement.context.registration).toBe(registration);
  }
});
