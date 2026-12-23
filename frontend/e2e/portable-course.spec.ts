import { expect, test } from '@playwright/test';
import { readFile } from 'node:fs/promises';
import { csrfHeaders, login, post } from './exam-helpers';
import { materialPdf } from '../demo/materialPdf';
import type { Course, Exam } from '../src/types';

const base = process.env.E2E_SUBPATH || '';

test('a manager restores an offline course as a draft with fresh files and an explicit assessment link', async ({page}) => {
  test.setTimeout(180_000);
  await login(page);
  const title = 'Portable course ' + Date.now();
  const course = await post<Course>(page, 'courses/', {
    title, published: true, blocks: [{type:'heading', text:'Workshop'}],
  });
  const path = 'courses/' + course.id + '/';
  const exam = await post<Exam>(page, 'exams/', {
    title: 'PPE ' + Date.now(), published: false,
    questions: [{type:'single', description:'Choose the safe action', options:['Report', 'Ignore'], solution:[0], points:100}],
  });
  await post(page, path + 'assessments/', {exam:exam.id});
  const first = await post<{lessons:{id:number;revision:number}[]}>(page, path + 'lessons/', {
    module:'Setup', title:'Inspection', body:'Review the controls.',
  });
  const manual = Buffer.from(materialPdf());
  const upload = await page.request.post(base + '/api/' + path + 'materials/', {
    headers: await csrfHeaders(page),
    multipart:{title:'Guide', file:{name:'manual.pdf', mimeType:'application/pdf', buffer:manual}},
  });
  expect(upload.status()).toBe(201);
  const material = await upload.json();
  await post(page, path + 'lessons/', {...first.lessons[0], published:true, resources:[material.id], exam:exam.id});
  await page.goto(base + '/authoring');
  const row = page.locator('.training-row').filter({hasText:title});
  await page.locator('.training-row').first().waitFor();
  const search = page.getByLabel('Search courses');
  if (await search.isVisible()) await search.fill(title);
  await row.locator('summary').click({timeout:20_000});
  await row.getByRole('button', {name:'Export course'}).click({timeout:10_000});
  const exporter = page.getByRole('dialog', {name:'Export course'});
  const download = async (name:string) => {
    const pending = page.waitForEvent('download',{timeout:20_000});
    await exporter.getByRole('button', {name}).click();
    const file = await pending;
    return {name:file.suggestedFilename(), buffer:await readFile(await file.path())};
  };
  const archive = await download('Download ZIP');
  const markdown = await download('Download Markdown');
  expect(markdown.buffer.toString()).toContain('#### Inspection');
  expect(archive.name).toMatch(/\.zip$/);
  await page.keyboard.press('Escape');
  await page.locator('.page-heading summary').filter({hasText:'More'}).click();
  await page.getByRole('button', {name:'Import course'}).click();
  const dialog = page.getByRole('dialog', {name:'Import course'});
  const file = dialog.locator('input[type=file]');
  await file.setInputFiles({...markdown, mimeType:'text/markdown'});
  await dialog.getByRole('button', {name:'Preview import'}).click();
  await expect(dialog).toContainText('Inspection');
  await file.setInputFiles({...archive, mimeType:'application/zip'});
  await expect(dialog.getByRole('button', {name:'Create draft'})).toHaveCount(0);
  await dialog.getByRole('button', {name:'Preview import'}).click();
  await expect(dialog).toContainText('Guide');
  const submit = dialog.getByRole('button', {name:'Create draft'});
  await expect(submit).toBeDisabled();
  await dialog.getByRole('combobox', {name:exam.title}).selectOption({value:String(exam.id)});
  for (const width of [390,1440]) {
    await page.setViewportSize({width,height:844});
    expect(await dialog.evaluate(el=>el.scrollWidth-el.clientWidth)).toBeLessThanOrEqual(1);
  }
  const created = page.waitForResponse(res=>res.url().endsWith('/api/courses/restore/') && res.status()===201);
  await submit.click();
  const draft = await (await created).json();
  expect(draft.id).not.toBe(course.id);
  await dialog.getByRole('link', {name:'Open draft'}).click();
  await expect(page.getByLabel('Course title', {exact:true})).toHaveValue(title,{timeout:20_000});
  const saved = await (await page.request.get(base + '/api/courses/' + draft.id + '/lessons/')).json();
  expect(saved.lessons[0]).toMatchObject({published:false, exam:exam.id, resources:[saved.materials[0].id]});
  expect(saved.materials[0].id).not.toBe(material.id);
  expect((await (await page.request.get(saved.materials[0].download_url)).body()).equals(manual)).toBe(true);
});
