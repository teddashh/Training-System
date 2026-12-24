import { expect, test, type FrameLocator, type Page } from '@playwright/test';
import { execFileSync } from 'node:child_process';
import { existsSync, readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { join } from 'node:path';
import { preview, type PreviewServer } from 'vite';

const root = fileURLToPath(new URL('../', import.meta.url));
const base = '/Training-System/demo/';
let server: PreviewServer;
let url: string;
test.beforeAll(async () => {
  test.setTimeout(180000);
  const outDir = process.env.SHOWCASE_DIST || join(root, 'dist-demo');
  if (!existsSync(join(outDir, 'courses/handover-zh-TW.zip'))) {
    execFileSync('npm', ['run', 'build:demo'], {cwd:root});
  }
  server = await preview({root, configFile:false, base, build:{outDir}, preview:{host:'127.0.0.1',port:0}});
  const address = server.httpServer.address();
  if (!address || typeof address === 'string') throw Error('No preview port');
  url = 'http://127.0.0.1:' + address.port + base;
});
test.afterAll(async () => { await server?.close(); });

async function reopen(page:Page, slug:string) {
  const close = page.locator('.learning-player .modal-footer .primary');
  await close.click();
  await expect(close).toHaveCount(0);
  await page.reload();
  await page.locator('[data-course="' + slug + '"] .case-actions .primary').click();
}

async function downloadAid(page:Page, frame:FrameLocator, filename:string) {
  const download = page.waitForEvent('download');
  await frame.locator('.job-aid').click();
  const file = await download;
  expect(file.suggestedFilename()).toBe(filename);
  const html = readFileSync(await file.path(), 'utf8');
  expect(html).not.toMatch(/<(?:script|iframe|img|link)\b|cmi\.|https?:\/\//i);
  return html;
}

test('a physical count survives re-entry and a missed decision links back to the evidence without losing the attempt', async ({page}) => {
  await page.setViewportSize({width:360,height:800});
  await page.goto(url + '?lang=zh-TW&course=handover');
  const frame = page.frameLocator('.scorm-frame');
  const slider = frame.locator('.workbench input');
  await slider.fill('112');
  await expect(frame.locator('.lab-note')).toContainText('4');
  await slider.fill('108');
  await reopen(page,'handover');
  await expect(slider).toHaveValue('108');
  for (let n=0; n<2; n++) await frame.locator('.primary').click();
  await slider.fill('8');
  await expect(frame.locator('.lot-totals')).toContainText('116');
  await frame.locator('.primary').click();
  await frame.locator('.practice').click();
  for (const n of [0,2]) await frame.locator('.choice').nth(n).click();
  await frame.locator('.primary').click();
  await frame.locator('.wrong .review-lesson').click();
  await expect(frame.locator('.teaching small')).toContainText('1 / 3');
  await expect(slider).toHaveValue('108');
  await expect(frame.locator('header')).toContainText('75%');
  await reopen(page,'handover');
  await expect(frame.locator('.teaching small')).toContainText('1 / 3');
  await frame.locator('.primary').click();
  await expect(frame.locator('.wrong')).toBeVisible();
  await expect(frame.locator('.choice[aria-pressed=true]')).toHaveCount(2);
  await frame.locator('.leave-practice').click();
  const aid = await downloadAid(page,frame,'handover-zh-TW.html');
  expect(aid).toContain('工作檢核表');
  expect(aid).toContain('116');
  expect(aid).not.toContain('A71');
  await frame.locator('.summary .primary').click();
  await expect(frame.locator('.completed')).toBeVisible();
  expect(await downloadAid(page,frame,'handover-zh-TW.html')).toBe(aid);
});

for (const {slug,lang,fields,proof} of [
  {slug:'payments',lang:'zh-TW',fields:[0,1],proof:'5806'},
  {slug:'ai',lang:'es',fields:[0,0,0],proof:'12 jul'},
  {slug:'digital-tools',lang:'en',fields:[2,0],proof:'$8,920'},
]) test(slug + ' saves a reversible, evidence-based work record and exports a standalone checklist', async ({page}) => {
  await page.setViewportSize({width:320,height:820});
  await page.goto(url + '?lang=' + lang + '&course=' + slug);
  const frame = page.frameLocator('.scorm-frame');
  const sources = frame.locator('.sources button');
  await sources.last().click();
  const rows = frame.locator('.worksheet select');
  await rows.first().selectOption(String((fields[0]+1) % 2));
  await expect(frame.locator('.lab-note')).toBeVisible();
  await reopen(page,slug);
  await expect(sources.last()).toHaveAttribute('aria-pressed','true');
  await expect(rows.first()).toHaveValue(String((fields[0]+1) % 2));
  for (const [index,source] of fields.entries()) await rows.nth(index).selectOption(String(source));
  await expect(frame.locator('.lab-note')).toContainText(proof);
  expect(await frame.locator('body').evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
  await frame.locator('.primary').click();
  await frame.locator('.lesson-actions button').first().click();
  for (const [index,source] of fields.entries()) await expect(rows.nth(index)).toHaveValue(String(source));
  for (let i=0;i<3;i++) await frame.locator('.primary').click();
  const name = slug + '-' + lang + '.html';
  const aid = await downloadAid(page,frame,name);
  expect(aid).toContain('lang="' + lang + '"');
  expect(aid).toContain(proof);
  for (const line of await frame.locator('.checklist li').allTextContents()) expect(aid).toContain(line);
  await frame.locator('.summary .primary').click();
  await expect(frame.locator('.completed')).toBeVisible();
  expect(await downloadAid(page,frame,name)).toBe(aid);
});
