import { expect, test } from '@playwright/test';
import { findTraining } from './navigation';
import { login, post } from './exam-helpers';

test('multi-SCO launch, completion, sequential navigation and resume', async ({ page }) => {
  test.setTimeout(90000);
  await login(page);
  const title = 'Structured SCORM ' + Date.now();
  const course = await post<{id: number}>(page, 'courses/', {title, published: true, blocks: []});
  const {default: JSZip} = await import('../../vendor/scormly/node_modules/jszip/lib/index.js');
  const zip = new JSZip();
  zip.file('imsmanifest.xml', `<manifest xmlns:adlcp="urn:adl" xmlns:imsss="urn:seq">
    <metadata><schemaversion>2004 4th Edition</schemaversion></metadata>
    <organizations default="org"><organization identifier="org">
      <item identifier="unit"><title>Safety</title>
        <item identifier="first" identifierref="a"><title>Overview</title></item>
        <item identifier="second" identifierref="b"><title>Lab</title></item>
        <imsss:sequencing><imsss:controlMode choice="false" flow="true"/></imsss:sequencing>
      </item>
    </organization></organizations>
    <resources>
      <resource identifier="b" adlcp:scormType="sco" href="lab.html"/>
      <resource identifier="a" adlcp:scormType="sco" href="overview.html"/>
    </resources></manifest>`);
  for (const file of ['overview', 'lab']) {
    zip.file(file + '.html', `<!doctype html><body><h1>${file}</h1>
      <p id="bookmark"></p><button id="done">Complete</button><button id="move">Advance</button>
      <script>const api=parent.API_1484_11;api.Initialize('');
      document.getElementById('bookmark').textContent=api.GetValue('cmi.location')||'New activity';
      document.getElementById('done').onclick=()=>{
        api.SetValue('cmi.location','${file} bookmark');
        api.SetValue('cmi.completion_status','completed');api.Commit('');
      };
      document.getElementById('move').onclick=()=>{api.SetValue('adl.nav.request','continue');api.Terminate('')};
      </script></body>`);
  }
  const buffer = await zip.generateAsync({type: 'nodebuffer'});
  await page.goto('/authoring');
  const row = await findTraining(page, title);
  await row.locator('summary').click();
  await row.getByRole('button', {name: 'Upload SCORM', exact: true}).click();
  const uploaded = page.waitForResponse(r => r.url().endsWith('/api/courses/' + course.id + '/upload/'));
  await page.locator('input[type=file]').setInputFiles({name: 'multi.zip', mimeType: 'application/zip', buffer});
  expect((await uploaded).ok()).toBeTruthy();
  await page.goto('/courses?course=' + course.id + '&action=learn');
  const player = page.frameLocator('iframe[title="SCORM course player"]').frameLocator('#sco');
  const next = page.getByRole('button', {name: 'Next', exact: true});
  const previous = page.getByRole('button', {name: 'Previous', exact: true});
  await expect(player.getByRole('heading')).toHaveText('overview');
  await expect(next).toBeDisabled();
  await expect(page.getByRole('combobox', {name: 'Lesson', exact: true})).toContainText('Safety / Lab');
  await player.getByRole('button', {name: 'Complete'}).click();
  await expect(next).toBeEnabled();
  await next.click();
  await expect(player.getByRole('heading')).toHaveText('lab');
  await expect(player.locator('#bookmark')).toHaveText('New activity');
  await previous.click();
  await expect(player.locator('#bookmark')).toHaveText('overview bookmark');
  await player.getByRole('button', {name: 'Advance'}).click();
  await expect(player.getByRole('heading')).toHaveText('lab');
  await page.setViewportSize({width: 390, height: 844});
  await player.getByRole('button', {name: 'Complete'}).click();
  await expect(page.getByText('Course completed and progress saved', {exact: true})).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBeTruthy();
  await page.getByRole('button', {name: 'Save and close', exact: true}).click();
  await expect(page.locator('iframe[title="SCORM course player"]')).toHaveCount(0);
});

test('rollup reports the assessment outcome and routes a failed SCO through review and retry', async ({page}) => {
  test.setTimeout(90000);
  await login(page);
  const title = 'Remediation ' + Date.now();
  const course = await post<{id: number}>(page, 'courses/', {title, published: true, blocks: []});
  const {default: JSZip} = await import('../../vendor/scormly/node_modules/jszip/lib/index.js');
  const zip = new JSZip();
  zip.file('imsmanifest.xml', `<manifest>
    <metadata><schemaversion>2004 4th Edition</schemaversion></metadata>
    <organizations><organization identifier="course">
      <item identifier="intro" identifierref="a"><title>Briefing</title></item>
      <item identifier="quiz" identifierref="b"><title>Safety quiz</title>
        <sequencing><sequencingRules>
          <postConditionRule><ruleConditions><ruleCondition operator="not" condition="satisfied"/></ruleConditions>
          <ruleAction action="previous"/></postConditionRule>
          <postConditionRule><ruleConditions><ruleCondition condition="satisfied"/></ruleConditions>
          <ruleAction action="continue"/></postConditionRule>
        </sequencingRules></sequencing>
      </item>
      <item identifier="end" identifierref="c"><title>Debrief</title></item>
      <sequencing><controlMode choice="false" flow="true"/></sequencing>
    </organization></organizations>
    <resources>
      <resource identifier="a" scormtype="sco" href="briefing.html"/>
      <resource identifier="b" scormtype="sco" href="quiz.html"/>
      <resource identifier="c" scormtype="sco" href="debrief.html"/>
    </resources></manifest>`);
  for (const lesson of ['briefing', 'quiz', 'debrief']) {
    zip.file(lesson + '.html', `<!doctype html><body><h1>${lesson}</h1><p id="entry"></p>
    <button id="fail">Fail</button><button id="pass">Pass</button><button id="end">Finish</button>
    <script>
      const api = parent.API_1484_11; api.Initialize("");
      document.querySelector('#entry').textContent = api.GetValue('cmi.entry');
      function mark(pass) {
        api.SetValue('cmi.completion_status', 'completed');
        api.SetValue('cmi.success_status', pass ? 'passed' : 'failed');
        if ('${lesson}' === 'quiz') api.SetValue('cmi.score.scaled', pass ? '0.9' : '0.25');
        api.Commit('');
      }
      document.querySelector('#pass').onclick = () => mark(true);
      document.querySelector('#fail').onclick = () => mark(false);
      document.querySelector('#end').onclick = () => api.Terminate('');
    </script></body>`);
  }
  const buffer = await zip.generateAsync({type: 'nodebuffer'});
  await page.goto('/authoring');
  const row = await findTraining(page, title);
  await row.locator('summary').click();
  await row.getByRole('button', {name: 'Upload SCORM', exact: true}).click();
  const upload = page.waitForResponse(r => r.url().endsWith('/api/courses/' + course.id + '/upload/'));
  await page.locator('input[type=file]').setInputFiles({name: 'routes.zip', mimeType: 'application/zip', buffer});
  expect((await upload).ok()).toBe(true);
  await page.goto('/courses?course=' + course.id + '&action=learn');
  const player = page.frameLocator('iframe[title="SCORM course player"]').frameLocator('#sco');
  const nav = page.getByRole('navigation', {name: 'Lessons'});
  await player.locator('#pass').click();
  await nav.getByRole('button', {name: 'Next'}).click();
  await expect(player.getByRole('heading')).toHaveText('quiz');
  await player.locator('#fail').click();
  await expect(nav.getByRole('button', {name: 'Review lesson'})).toBeEnabled();
  await expect(nav).toContainText('Failed');
  await expect(nav).toContainText('0.25');
  await player.locator('#end').click();
  await expect(player.getByRole('heading')).toHaveText('briefing');
  await expect(player.locator('#entry')).toHaveText('ab-initio');
  await page.setViewportSize({width: 390, height: 844});
  await player.locator('#pass').click();
  await nav.getByRole('button', {name: 'Retry'}).click();
  await expect(player.getByRole('heading')).toHaveText('quiz');
  await expect(player.locator('#entry')).toHaveText('ab-initio');
  await player.locator('#pass').click();
  await expect(nav).toContainText('0.9');
  await player.locator('#end').click();
  await expect(player.getByRole('heading')).toHaveText('debrief');
  await player.locator('#pass').click();
  await expect(nav).toContainText('Passed');
  await expect(page.getByText('Course completed and progress saved', {exact: true})).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBeTruthy();
});

for (const redraw of [false, true]) {
test(redraw ? 'shared cluster rules redraw one lesson on retry and keep the final limit' :
  'bounded retries wait for termination, honor the final result and close on exitAll', async ({page}) => {
  test.setTimeout(90000);
  await login(page);
  const title = 'Attempt limits ' + Date.now();
  const course = await post<{id: number}>(page, 'courses/', {title, published: true, blocks: []});
  const {default: JSZip} = await import('../../vendor/scormly/node_modules/jszip/lib/index.js');
  const zip = new JSZip();
  zip.file('imsmanifest.xml', `<manifest>
    <metadata><schemaversion>2004 4th Edition</schemaversion></metadata>
    <organizations><organization identifier="course">
      ${redraw ? `<item identifier="pool">
        <item identifier="quiz" identifierref="a"><title>Assessment</title></item>
        <item identifier="alternate" identifierref="c"><title>Alternate</title></item>
        <sequencing IDRef="two">
          <randomizationControls selectionTiming="onEachNewAttempt" selectCount="1"/>
        </sequencing>` :
        '<item identifier="quiz" identifierref="a"><title>Assessment</title><sequencing IDRef="two"/>'}
      </item>
      <item identifier="lab" identifierref="b"><title>Lab</title></item>
      <sequencing><controlMode choice="false" flow="true" forwardOnly="true"/>
        <limitConditions attemptLimit="1"/></sequencing>
    </organization></organizations>
    <resources>
      <resource identifier="a" scormtype="sco" href="quiz.html"/>
      <resource identifier="b" scormtype="sco" href="lab.html"/>
      ${redraw ? '<resource identifier="c" scormtype="sco" href="alternate.html"/>' : ''}
    </resources>
    <sequencingCollection>
      <sequencing ID="two"><sequencingRules>
        <postConditionRule><ruleConditions><ruleCondition operator="not" condition="satisfied"/></ruleConditions>
        <ruleAction action="retry"/></postConditionRule>
      </sequencingRules><limitConditions attemptLimit="2"/></sequencing>
    </sequencingCollection></manifest>`);
  for (const lesson of redraw ? ['quiz', 'lab', 'alternate'] : ['quiz', 'lab']) {
    zip.file(lesson + '.html', `<!doctype html><body><h1>${lesson}</h1>
    <button id="fail">Mark failed</button><button id="pass">Pass</button><button id="end">Finish</button>
    <script>
      const api = parent.API_1484_11; api.Initialize("");
      function mark(status) {
        api.SetValue('cmi.completion_status', 'completed');
        api.SetValue('cmi.success_status', status);
        api.Commit('');
      }
      document.querySelector('#fail').onclick = () => mark('failed');
      document.querySelector('#pass').onclick = () => mark('passed');
      document.querySelector('#end').onclick = () => {
        api.SetValue('adl.nav.request', '${redraw ? 'exit' : 'continue'}');
        api.Terminate('');
      };
    </script></body>`);
  }
  const buffer = await zip.generateAsync({type: 'nodebuffer'});
  await page.goto('/authoring');
  const row = await findTraining(page, title);
  await row.locator('summary').click();
  await row.getByRole('button', {name: 'Upload SCORM', exact: true}).click();
  const upload = page.waitForResponse(r => r.url().endsWith('/api/courses/' + course.id + '/upload/'));
  await page.locator('input[type=file]').setInputFiles({name: 'limited.zip', mimeType: 'application/zip', buffer});
  expect((await upload).ok()).toBe(true);
  const path = '/courses?course=' + course.id + '&action=learn';
  await page.goto(path);
  const frame = 'iframe[title="SCORM course player"]';
  const player = page.frameLocator(frame).frameLocator('#sco');
  const nav = page.getByRole('navigation', {name: 'Lessons'});
  await player.locator('#fail').click();
  await expect(nav.getByRole('button', {name: 'Retry'})).toBeEnabled();
  await expect(nav).toContainText('Attempts 1/2');
  await player.locator('#end').click();
  if (redraw) {
    // Exit closes the frame. On reopen the server still owns the pending retry.
    await expect(page.locator(frame)).toHaveCount(0);
    await page.goto(path);
  }
  await expect(nav).toContainText('Attempts 2/2');
  await expect(nav.locator('option')).toHaveCount(2);
  await expect(player.getByRole('heading')).toHaveText(await nav.locator('select').inputValue());
  await page.setViewportSize({width: 390, height: 844});
  await player.locator('#fail').click();
  await expect(nav).toContainText('Failed');
  // Commit is a preview. An updated result in this same attempt can still pass.
  await player.locator('#pass').click();
  await expect(nav.getByRole('button', {name: 'Next'})).toBeEnabled();
  await player.locator('#end').click();
  if (redraw) {
    await expect(page.locator(frame)).toHaveCount(0);
    await page.goto(path);
  }
  await expect(player.getByRole('heading')).toHaveText('lab');
  await player.locator('#pass').click();
  await expect(nav).toContainText('Passed');
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBeTruthy();
  await player.locator('#end').click();
  await expect(page.locator(frame)).toHaveCount(0);
  await page.goto(path);
  await expect(page.getByText('No attempts remain for this course.', {exact: true})).toBeVisible();
});
}

async function openChoiceCourse(page: import('@playwright/test').Page, untracked = false, bounded = false) {
  await login(page);
  const title = 'Targeted navigation ' + Date.now();
  const course = await post<{id: number}>(page, 'courses/', {title, published: true, blocks: []});
  const {default: JSZip} = await import('../../vendor/scormly/node_modules/jszip/lib/index.js');
  const zip = new JSZip();
  zip.file('imsmanifest.xml', '<manifest><metadata><schemaversion>2004 4th Edition</schemaversion></metadata>' +
    '<organizations><organization identifier="course"><item identifier="first" identifierref="a"/>' +
    '<item identifier="second" identifierref="b">' +
    (untracked ? '<sequencing><deliveryControls tracked="false"/></sequencing>' : '') +
    '</item>' +
    (bounded ? '<sequencing><controlMode choice="true" flow="true" forwardOnly="false"/>' +
      '<limitConditions attemptLimit="2"/></sequencing>' : '') +
    '</organization></organizations><resources>' +
    '<resource identifier="a" scormtype="sco" href="overview.html"/>' +
    '<resource identifier="b" scormtype="sco" href="lab.html"/></resources></manifest>');
  for (const lesson of ['overview', 'lab']) {
    zip.file(lesson + '.html', '<!doctype html><body><h1>' + lesson + '</h1><button>Jump</button>' +
      '<script>const api=parent.API_1484_11;api.Initialize("");' +
      'document.body.insertAdjacentHTML("beforeend","<p></p><button id=drop>Discard</button>");' +
      'document.querySelector("p").textContent=api.GetValue("cmi.location")||"Start";' +
      'document.querySelector("#drop").onclick=()=>{api.SetValue("cmi.location","bookmark");api.Commit("");' +
      'api.SetValue("cmi.location","discarded");api.SetValue("cmi.completion_status","completed");' +
      'api.SetValue("adl.nav.request","abandon");api.Terminate("")};' +
      'document.querySelector("button").onclick=()=>{api.SetValue("adl.nav.request","{target=second}jump");' +
      'api.Terminate("")}</script></body>');
  }
  const buffer = await zip.generateAsync({type: 'nodebuffer'});
  await page.goto('/authoring');
  const row = await findTraining(page, title);
  await row.locator('summary').click();
  await row.getByRole('button', {name: 'Upload SCORM', exact: true}).click();
  const upload = page.waitForResponse(r => r.url().endsWith('/api/courses/' + course.id + '/upload/'));
  await page.locator('input[type=file]').setInputFiles({name: 'targets.zip', mimeType: 'application/zip', buffer});
  expect((await upload).ok()).toBe(true);
  const url = '/courses?course=' + course.id + '&action=learn';
  await page.goto(url);
  const player = page.frameLocator('iframe[title="SCORM course player"]').frameLocator('#sco');
  await expect(player.getByRole('heading')).toHaveText('overview');
  return {player, url};
}

test('a targeted SCO jump uses a newly authorized launch', async ({page}) => {
  const {player} = await openChoiceCourse(page);
  const move = page.waitForRequest(r => r.url().endsWith('/launch/') && r.method() === 'POST');
  await player.getByRole('button', {name: 'Jump'}).click();
  expect((await move).postDataJSON().navigation).toBe('jump');
  await expect(player.getByRole('heading')).toHaveText('lab');
});

test('bounded choice, previous and SCO jump share the same attempt', async ({ page }) => {
  const {player} = await openChoiceCourse(page, false, true);
  const lesson = page.getByRole('combobox', { name: 'Lesson', exact: true });
  await lesson.selectOption('second');
  await expect(player.getByRole('heading')).toHaveText('lab');
  await page.getByRole('button', { name: 'Previous', exact: true }).click();
  await expect(player.getByRole('heading')).toHaveText('overview');
  await player.getByRole('button', { name: 'Jump' }).click();
  await expect(player.getByRole('heading')).toHaveText('lab');
  await expect(page.getByText('Attempts 1/2')).toBeVisible();
});

test('discard closes the player and reopens the last explicitly committed bookmark', async ({page}) => {
  const {player, url} = await openChoiceCourse(page);
  await expect(player.locator('p')).toHaveText('Start');
  await player.getByRole('button', {name: 'Discard'}).click();
  await expect(page.locator('iframe[title="SCORM course player"]')).toHaveCount(0);
  await page.goto(url);
  await expect(player.getByRole('heading')).toHaveText('overview');
  await expect(player.locator('p')).toHaveText('bookmark');
});

test('a non-credit lesson shows its policy and transmits no answers on close', async ({page}) => {
  const {player} = await openChoiceCourse(page, true);
  await player.getByRole('button', {name: 'Jump'}).click();
  await expect(player.getByRole('heading')).toHaveText('lab');
  await expect(page.getByText('This lesson does not save answers or scores.')).toBeVisible();
  const save = page.waitForRequest(r => r.url().endsWith('/commit/') && r.method() === 'POST');
  await page.locator('.player-status').locator('..').getByRole('button', {name: 'Close', exact: true}).click();
  expect(Object.keys((await save).postDataJSON().cmi)).toEqual([]);
  await expect(page.locator('iframe[title="SCORM course player"]')).toHaveCount(0);
});
