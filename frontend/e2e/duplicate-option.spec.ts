import { test, expect } from '@playwright/test';
import { login, post, setOptions } from './exam-helpers';
import type { Course, Exam } from '../src/types';

const url = (path: string) => (process.env.E2E_SUBPATH || '') + path;

test('site duplicate option controls course and exam actions', async ({ page }) => {
  await login(page);
  const course = await post<Course>(page, 'courses/', {
    title: `Synthetic duplication workshop ${Date.now()}`, published: false,
  });
  const exam = await post<Exam>(page, 'exams/', {
    title: `Synthetic duplication assessment ${Date.now()}`, published: false,
    questions: [{ type: 'single', description: 'Choose the safe action', options: ['Report', 'Ignore'], solution: [0], points: 100 }],
  });
  try {
    for (const enabled of [false, true]) {
      await setOptions(page, { duplicate: enabled });
      await page.goto(url('/authoring'));
      const courseCard = page.locator('article').filter({ has: page.getByRole('heading', { name: course.title, exact: true }) });
      await expect(courseCard).toBeVisible();
      const courseMenu = courseCard.getByLabel(`More actions for ${course.title}`, { exact: true });
      await courseMenu.click();
      if (enabled) {
        await expect(courseCard.getByRole('button', { name: 'Duplicate', exact: true })).toBeVisible();
      } else {
        await expect(courseCard.getByRole('button', { name: 'Duplicate', exact: true })).toHaveCount(0);
      }
      await page.goto(url('/exams'));
      await expect(page.getByRole('heading', { name: exam.title, exact: true })).toBeVisible();
      await page.getByLabel(`More actions for ${exam.title}`, { exact: true }).click();
      const duplicate = page.getByRole('button', { name: 'Duplicate', exact: true });
      if (enabled) await expect(duplicate).toBeVisible();
      else await expect(duplicate).toHaveCount(0);
    }
  } finally {
    await setOptions(page, { duplicate: true });
    await page.reload();
  }
});
