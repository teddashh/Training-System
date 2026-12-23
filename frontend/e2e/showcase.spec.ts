import { expect, test, type FrameLocator } from '@playwright/test';
import { existsSync, readFileSync } from 'node:fs';
import { execFileSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { preview, type PreviewServer } from 'vite';
import { csrfHeaders, login, post } from './exam-helpers';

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

test('the gallery bookmarks recovery, separates learner results and retains a failed attempt after retry', async ({page}) => {
  test.setTimeout(90000);
  await page.setViewportSize({width: 390, height: 850});
  await page.goto(url + '?lang=zh-TW&course=handover');
  const frame = page.frameLocator('.scorm-frame');
  const close = page.locator('.learning-player .modal-footer .primary');
  await expect(frame.locator('.primary')).toBeDisabled();
  await answer(frame, [3,1]);
  await answer(frame, [0], false);
  await expect(frame.locator('small')).toContainText('補救演練');
  await page.locator('.learning-player .language-picker select').selectOption('es');
  await expect(frame.locator('small')).toContainText('Recuperación');
  await close.click();
  const card = page.locator('[data-course="handover"]');
  await expect(card.locator('.case-result')).toContainText('2/5');
  await page.reload();
  await card.locator('.primary').click();
  await answer(frame, [1]);
  await answer(frame, [0,1,2], false);
  await answer(frame, [1]);
  await expect(frame.locator('.summary h1')).toContainText('50%');
  await close.click();
  await card.locator('.primary').click();
  for (const picks of [[1,3],[2],[2,0,1],[1]]) await answer(frame,picks);
  await expect(frame.locator('.summary h1')).toContainText('100%');
  await close.click();
  await card.locator('button.btn:not(.primary)').click();
  const sessions = page.getByRole('dialog').locator('details');
  // Switching language, explicitly resuming, and retrying each launch a fresh SCORM session.
  await expect(sessions).toHaveCount(4);
  await sessions.first().locator('summary').click();
  await expect(sessions.first().locator('strong')).toHaveCount(4);
  await sessions.nth(1).locator('summary').click();
  await expect(sessions.nth(1).locator('strong')).toHaveCount(5);
  await page.keyboard.press('Escape');
  await page.locator('.demo-bar select').selectOption('learner');
  await expect(page.locator('.demo-bar select')).toHaveValue('learner');
  await expect(card.locator('.text-btn')).toHaveCount(0);
  await expect(card.locator('.case-result')).toHaveCount(0);
  await expect(card.locator('.primary')).toBeVisible();
});

test('downloaded SCORM 2004 package resumes and reports all four decisions through the isolated LMS', async ({page}) => {
  test.setTimeout(90000);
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
  await answer(frame, [1,3]);
  await close.click();
  await expect(close).toHaveCount(0);
  await page.goto(entry);
  await expect(frame.locator('small')).toContainText('2 / 4');
  for (const picks of [[2],[2,0,1],[1]]) await answer(frame, picks);
  await expect(frame.locator('.summary h1')).toContainText('100%');
  await close.click();
  await expect(close).toHaveCount(0);
  const report = await page.request.get('/api/courses/' + course.id + '/scorm-sessions/?mine=1');
  expect(report.ok()).toBeTruthy();
  const {items} = await report.json();
  expect(items[0]).toMatchObject({status:'completed',success:'passed',score:'100'});
  expect(items[0].interactions).toHaveLength(4);
  expect(items[0].interactions[2]).toMatchObject({type:'sequencing',result:'correct'});
});
