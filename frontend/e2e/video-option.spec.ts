import { test, expect } from '@playwright/test';
import { csrfHeaders, login, post, setOptions } from './exam-helpers';
import { materialPdf } from '../demo/materialPdf';
import type { Course } from '../src/types';

const url = (path: string) => (process.env.E2E_SUBPATH || '') + path;

test('disabled video uploads refuse MP4 and offer document uploads only', async ({ page }) => {
  await login(page);
  try {
    await setOptions(page, { video_materials: false });
    const course = await post<Course>(page, 'courses/', {
      title: `Document upload option ${Date.now()}`, delivery_mode: 'scheduled', published: false,
    });
    const base = url(`/api/courses/${course.id}/materials/`), headers = await csrfHeaders(page);
    const video = Buffer.from('\x00\x00\x00\x18ftypisom synthetic video');
    const start = await page.request.post(base + 'uploads/', {
      headers, data: { filename: 'synthetic.mp4', size: video.length },
    });
    expect(start.status()).toBe(400);
    expect(await start.text()).toContain('Upload a PDF, PPTX, PPT, DOCX or XLSX file up to 100 MB.');
    const direct = await page.request.post(base, {
      headers, multipart: { title: 'Refused clip', file: { name: 'synthetic.mp4', mimeType: 'video/mp4', buffer: video } },
    });
    expect(direct.status()).toBe(400);

    await page.goto(url(`/authoring/${course.id}?settings=1`));
    const section = page.locator('.materials-section');
    await expect(section.locator('input[type=file]')).toHaveAttribute('accept', '.pdf,.pptx,.ppt,.docx,.xlsx');
    await expect(section.locator('.field-hint')).toHaveText('Upload a PDF, PPTX, PPT, DOCX or XLSX file up to 100 MB.');
    await section.getByRole('textbox', { name: 'Title', exact: true }).fill('Permitted document');
    await section.locator('input[type=file]').setInputFiles({
      name: 'reference.pdf', mimeType: 'application/pdf', buffer: Buffer.from(materialPdf()),
    });
    await section.getByRole('button', { name: 'Add material', exact: true }).click();
    await expect(section.locator('.material-row')).toContainText('Permitted document');
    await expect(section.getByRole('alert')).toHaveCount(0);
  } finally {
    await setOptions(page, { video_materials: true });
    await page.reload();
  }
});
