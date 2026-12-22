import { readFile } from 'node:fs/promises';
import { expect, test } from '@playwright/test';
import { login, post } from './exam-helpers';
import { attachment, embedded, examples, inspectionProject, JSZip } from './studio-project';

const base = process.env.E2E_SUBPATH || '';

test('Studio preserves each authored block in preview, published source and the learner player', async ({ page }) => {
  test.setTimeout(180_000);
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.route(embedded, route => route.fulfill({ contentType: 'text/html', body: '<p>Tag reference</p>' }));
  await login(page);
  const title = 'Inbound inspection ' + Date.now();
  const course = await post<{ id: number }>(page, 'courses/', { title, published: true, blocks: [] });
  await page.goto(base + '/studio/#/app');
  const project = await inspectionProject(page, 'Initial procedure');
  await page.locator('input[type=file][accept*=".zip"]').setInputFiles(project);
  const titleBox = page.getByLabel('Content title', { exact: true });
  await expect(titleBox).toHaveValue('Initial procedure', { timeout: 15_000 });
  await titleBox.fill(title);
  const ids = Object.keys(examples).map(type => 'dock-' + type);
  await expect(page.locator('[data-block-id]')).toHaveCount(ids.length);
  await page.locator('[data-tour=preview]').click();
  const preview = page.locator('#scormly-preview-content');
  await expect(preview.locator('[data-block]')).toHaveCount(ids.length);
  expect(await preview.locator('[data-block]').evaluateAll(nodes => nodes.map(n => n.getAttribute('data-block')))).toEqual(ids);
  await page.keyboard.press('Escape');

  const publish = page.getByRole('button', { name: 'Publish to course', exact: true });
  await publish.filter({ visible: true }).click();
  await page.getByLabel('Course', { exact: true }).selectOption(String(course.id));
  const upload = page.waitForResponse(r => r.url().endsWith('/courses/' + course.id + '/upload/') && r.request().method() === 'POST');
  await page.getByRole('region', { name: 'Publish to course' }).getByRole('button', { name: 'Publish to course' }).click();
  const uploaded = await upload;
  expect(uploaded.status()).toBe(201);
  const packageInfo = await uploaded.json();
  expect(packageInfo.version).toBe('1.2');
  const response = await page.request.get(base + '/api/courses/' + course.id + '/source/');
  expect(response.ok()).toBeTruthy();
  const backup = await JSZip.loadAsync(await response.body());
  const stored = JSON.parse(await backup.file('project.json')!.async('string'));
  expect(stored.title).toBe(title);
  expect(stored.lessons[0].blocks.map((b: { type: string }) => b.type)).toEqual(Object.keys(examples));
  expect(await backup.file('AGENTS.md')!.async('string')).toContain('project.json');
  expect(await backup.file('user-instructions.md')!.async('string')).toBe('Use the current tag colors.');

  await page.goto(base + '/courses');
  await page.locator('article').filter({ hasText: title }).getByRole('button', { name: 'Start learning' }).click();
  const sco = page.frameLocator('iframe[title="SCORM course player"]').frameLocator('#sco');
  await expect(sco.locator('.lesson-title')).toHaveText('Dock inspection', { timeout: 25_000 });
  await expect(sco.locator('.blocks > [data-block]')).toHaveCount(ids.length);
  expect(await sco.locator('.blocks > [data-block]').evaluateAll(nodes => nodes.map(n => n.getAttribute('data-block')))).toEqual(ids);

  const block = (type: keyof typeof examples) => sco.locator('[data-block="dock-' + type + '"]');
  await test.step('Read the exported lesson, structured content and media', async () => {
    await expect(block('heading').getByRole('heading', { level: 2 })).toHaveText('Inspect a delivery');
    await expect(block('paragraph').locator('strong')).toHaveText('packing list');
    await expect(block('list').locator('ol li')).toHaveText(examples.list.items);
    await expect(block('note')).toContainText(examples.note.text);
    await expect(block('table').getByRole('columnheader')).toHaveText(['Lot', 'Pallets']);
    await expect(block('table').getByRole('cell')).toHaveText(['5472', '3']);
    await expect(block('code').locator('code')).toHaveText(examples.code.code);
    await expect(block('quote')).toContainText(examples.quote.author);
    await expect(block('divider').getByRole('separator')).toHaveAccessibleName('Review the process');
    await expect(block('courseOutline').getByRole('button', { name: /Complete the handover/ })).toBeDisabled();
    await expect(block('columns')).toContainText('Record the lot code.');
    await expect(block('process')).toContainText('Move the approved lot.');
    await expect(block('comparison')).toContainText('Unsigned release');
    await expect(block('cards')).toContainText('Receiving');
    await expect(block('cards')).toContainText('Check the signed release.');
    await expect(block('imageText')).toContainText('The lot is on hold.');
    for (const type of ['image', 'imageText'] as const) {
      const img = block(type).getByRole('img', { name: 'Orange quarantine tag' });
      await expect(img).toHaveJSProperty('naturalWidth', 96);
    }

    const gallery = block('gallery');
    await gallery.locator('.sc-next').click();
    await expect(gallery.getByRole('img', { name: 'Green release tag' })).toHaveJSProperty('naturalWidth', 96);
    const frame = block('embed').frameLocator('iframe[title="Tag guide"]');
    await expect(frame.getByText('Tag reference')).toBeVisible();

    const gate = block('continue').getByRole('button');
    await expect(gate).toBeDisabled();
    await expect(block('video').locator('.video-gate')).toBeVisible();
    for (const type of ['audio', 'video'] as const) {
      const media = block(type);
      await media.locator('summary').click();
      await expect(media.getByText(examples[type].transcript)).toBeVisible();
      const clip = media.locator(type);
      await clip.evaluate(async (element: HTMLMediaElement) => {
        element.muted = true;
        await element.play();
      });
      await expect(clip).toHaveJSProperty('ended', true);
    }
    await expect(block('video').locator('.video-gate')).toBeHidden();
    await expect(gate).toBeDisabled();
    const captions = block('video').locator('track[kind=captions]');
    await captions.evaluate((el: HTMLTrackElement) => { el.track.mode = 'showing'; });
    await expect.poll(() => captions.evaluate((el: HTMLTrackElement) =>
      (el.track.cues?.[0] as VTTCue | undefined)?.text)).toBe('Hold');

    const downloading = page.waitForEvent('download');
    await block('attachment').getByRole('link', { name: 'log.txt' }).click();
    const download = await downloading;
    expect(download.suggestedFilename()).toBe('log.txt');
    expect(await readFile(await download.path(), 'utf8')).toBe(attachment);
  });

  await test.step('Operate the published interactive controls with the keyboard and pointer', async () => {
    const tabs = block('tabs');
    await tabs.getByRole('tab', { name: 'Record' }).press('ArrowRight');
    await expect(tabs.getByRole('tabpanel')).toHaveText('Check the signed release.');
    const accordion = block('accordion');
    await accordion.getByRole('button', { name: 'Record' }).click();
    await expect(accordion.getByText('Record the lot code.')).toBeVisible();
    const flashcard = block('flashcards').getByRole('button');
    await flashcard.press('Enter');
    await expect(flashcard).toHaveAccessibleName('Ask the shift lead.');
    const scenario = block('scenario');
    await scenario.getByRole('button', { name: 'Check the tag first' }).click();
    await expect(scenario.getByText('I will wait here.')).toBeVisible();
    const spot = block('hotspot');
    await spot.getByRole('button', { name: /Lot number/ }).click();
    await expect(spot.getByRole('dialog')).toContainText('Match the invoice.');
    await spot.getByRole('dialog').getByRole('button').click();
    const timeline = block('timeline');
    await timeline.locator('.stepper-dot').last().click();
    await expect(timeline).toContainText('Move the approved lot.');
    const steps = block('steps');
    await steps.locator('.sc-steps-nav button').last().click();
    await expect(steps).toContainText('Check the signed release.');
    const slider = block('beforeAfter').getByRole('slider');
    await slider.press('End');
    await expect(slider).toHaveAttribute('aria-valuenow', '100');
    await slider.press('ArrowLeft');
    await expect(slider).toHaveAttribute('aria-valuenow', '95');
  });

  await test.step('Require all tasks, score five question formats and save completion in the LMS', async () => {
    const gate = block('continue').getByRole('button');
    const reflection = block('reflection');
    await reflection.getByRole('textbox').fill('Note the lot and time.');
    await reflection.getByRole('button').click();
    await expect(reflection.getByText(examples.reflection.sample)).toBeVisible();

    const quiz = block('quiz');
    await quiz.getByRole('radio', { name: 'Vendor' }).check();
    await quiz.getByRole('button', { name: /Submit/ }).click();
    await expect(quiz).toContainText('Ask the inspector.');
    await expect(gate).toBeDisabled();
    await quiz.locator('.quiz-result button').click();

    await quiz.getByRole('radio', { name: 'Inspector' }).check();
    await quiz.getByRole('checkbox', { name: 'Lot ID' }).check();
    await quiz.getByRole('checkbox', { name: 'Timestamp' }).check();
    await quiz.getByRole('combobox', { name: 'Dock' }).selectOption('Receive');
    await quiz.getByRole('combobox', { name: 'Lab' }).selectOption('Test');
    const items = quiz.getByRole('listitem');
    if (await items.first().getByText('Move goods').count()) {
      await items.first().getByRole('button', { name: /Move down/i }).click();
    }
    await expect(items.first()).toContainText('Verify status');
    await quiz.getByRole('textbox').fill('log');
    await quiz.getByRole('button', { name: /Submit/ }).click();
    await expect(quiz.locator('.quiz-score')).toContainText('100%');
    await expect(quiz).toContainText('Signature confirmed.');

    const sorting = block('ordering');
    await sorting.getByRole('combobox', { name: /Orange/ }).selectOption('held');
    await sorting.getByRole('combobox', { name: /Green/ }).selectOption('ready');
    await sorting.getByRole('button').click();
    await expect(sorting.locator('.quiz-score')).toContainText('100%');
    await expect(gate).toBeDisabled();
    const blanks = block('fillBlanks');
    await blanks.getByRole('textbox').fill('lot');
    await blanks.getByRole('button').click();
    await expect(blanks.locator('.quiz-score')).toContainText('100%');
    await expect(gate).toBeEnabled();

    const saved = page.waitForResponse(response =>
      response.url().endsWith('/api/scorm/' + packageInfo.id + '/commit/') &&
      response.request().postDataJSON()?.cmi?.['cmi.core.lesson_status'] === 'passed');
    await gate.click();
    await expect(sco.locator('.lesson-title')).toHaveText('Complete the handover');
    await sco.locator('#advance-btn').click();
    await expect(sco.locator('.finish-score')).toContainText('100%');
    const committed = await saved;
    expect(committed.ok()).toBeTruthy();
    expect((await committed.json()).progress).toBe(100);
    const { cmi } = committed.request().postDataJSON();
    expect(Number(cmi['cmi.core.score.raw'])).toBe(100);
    await page.getByRole('button', { name: 'Save and close' }).click();
    await expect(page.getByRole('dialog')).toHaveCount(0);
    const updated = await page.request.get(base + '/api/courses/' + course.id + '/');
    expect((await updated.json()).progress).toBe(100);
  });
});

test('Studio keeps imported projects distinct and reverses in-place ZIP updates', async ({ page }) => {
  test.setTimeout(90_000);
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.route(embedded, route => route.fulfill({ contentType: 'text/html', body: '<p>Tag reference</p>' }));
  await login(page);
  await page.goto(base + '/studio/#/app');
  const open = async (title: string) => {
    const project = await inspectionProject(page, title);
    await page.locator('input[type=file][accept*=".zip"]').setInputFiles(project);
  };
  const choose = async (title: string, choice: 'Update' | 'Open as new' | 'Cancel') => {
    await page.getByTitle('Content options', { exact: true }).filter({ visible: true }).click();
    await page.getByRole('menuitem', { name: /^Projects…/ }).click();
    await open(title);
    await page.getByRole('dialog').getByRole('button', { name: choice, exact: true }).click();
  };
  const title = page.getByLabel('Content title', { exact: true });
  const save = page.locator('[data-tour=save]').filter({ visible: true });
  const saveLocally = async () => {
    await save.click();
    await expect(save).toHaveText('Saved locally', { timeout: 15_000 });
  };
  await open('Original');
  await expect(title).toHaveValue('Original');
  await expect(page).toHaveURL(/browser/);
  const original = page.url();

  await choose('Revision', 'Update');
  await expect(title).toHaveValue('Revision');
  await expect(page).toHaveURL(original);
  await page.getByRole('button', { name: 'Undo', exact: true }).click();
  await expect(title).toHaveValue('Original');
  await page.keyboard.press('ControlOrMeta+Shift+z');
  await expect(title).toHaveValue('Revision');
  await saveLocally();
  await page.reload();
  await expect(title).toHaveValue('Revision', { timeout: 15_000 });
  await page.getByRole('button', { name: 'Undo', exact: true }).click();
  await expect(title).toHaveValue('Original');
  await page.getByRole('button', { name: 'Redo', exact: true }).click();
  await expect(title).toHaveValue('Revision');

  await saveLocally();
  await choose('Separate', 'Open as new');
  await expect(title).toHaveValue('Separate');
  await expect(page).toHaveURL(/browser/);
  expect(page.url()).not.toBe(original);
  await saveLocally();
  await page.reload();
  await expect(title).toHaveValue('Separate', { timeout: 15_000 });
  await page.goto(original);
  await page.reload();
  await expect(title).toHaveValue('Revision', { timeout: 15_000 });
});

test('A storage-limited tab can still open the ZIP and preview its assets', async ({ page }) => {
  await page.addInitScript(() => Object.defineProperty(navigator.storage, 'getDirectory', { value: undefined }));
  await page.route(embedded, route => route.fulfill({ contentType: 'text/html', body: '<p>Tag reference</p>' }));
  await login(page);
  await page.goto(base + '/studio/#/app');
  const project = await inspectionProject(page, 'Temporary');
  await page.locator('input[type=file][accept*=".zip"]').setInputFiles(project);
  await expect(page.getByLabel('Content title', { exact: true })).toHaveValue('Temporary', { timeout: 15_000 });
  await expect(page).not.toHaveURL(/browser/);
  await page.locator('[data-tour=preview]').click();
  const preview = page.locator('#scormly-preview-content');
  await expect(preview.locator('[data-block="dock-image"] img')).toHaveJSProperty('naturalWidth', 96);
});

test('Studio repairs duplicate IDs and preserves author edits in the downloaded backup', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.addInitScript(() => Object.defineProperty(navigator.storage, 'getDirectory', { value: undefined }));
  await login(page);
  await page.goto(base + '/studio/#/app');
  const source = new JSZip();
  source.file('project.json', JSON.stringify({
    id: 'dispatch', title: 'Dispatch', theme: 'company', settings: {}, lessons: [
      { id: 'load', title: 'Load check', status: 'published', blocks: [
        { id: 'first', type: 'heading', data: examples.heading, settings: {} },
        { id: 'first', type: 'paragraph', data: examples.paragraph, settings: {} },
      ] },
      { id: 'load', title: 'Unfinished', status: 'invalid', blocks: [] },
    ],
  }));
  const repaired = page.waitForEvent('console', message => message.text().includes('Repaired project.json'));
  await page.locator('input[type=file][accept*=".zip"]').setInputFiles({
    name: 'dispatch.zip', mimeType: 'application/zip', buffer: await source.generateAsync({ type: 'nodebuffer' }),
  });
  expect((await repaired).text()).toContain('invalid status');
  const blocks = page.locator('[data-block-id]');
  await expect(blocks).toHaveCount(2);
  const paragraph = blocks.last().locator('[contenteditable=true]');
  await paragraph.fill('Use the revised manifest.');
  await paragraph.blur();
  await blocks.last().getByRole('button', { name: 'Drag to reorder' }).click({ button: 'right' });
  await page.getByRole('menuitem', { name: /Move up/ }).click();
  await expect(blocks.first()).toContainText('Use the revised manifest.');

  const downloading = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Download backup', exact: true }).click();
  const saved = await JSZip.loadAsync(await readFile(await (await downloading).path()));
  const { lessons } = JSON.parse(await saved.file('project.json')!.async('string'));
  expect(lessons[1]).toMatchObject({ title: 'Unfinished', status: 'draft' });
  expect(lessons[1].id).not.toBe(lessons[0].id);
  const [edited, heading] = lessons[0].blocks;
  expect(edited.id).not.toBe(heading.id);
  expect(edited.type).toBe('paragraph');
  expect(edited.data.html).toContain('Use the revised manifest.');
  expect(heading).toMatchObject({ type: 'heading', id: 'first' });
});
