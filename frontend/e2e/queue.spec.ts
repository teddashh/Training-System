import { expect, test } from '@playwright/test';
import { login } from './exam-helpers';

test('an administrator can confirm a single retry for the displayed program job', async ({page}) => {
  await login(page);
  await page.setViewportSize({width:390, height:844});
  const job = {job:crypto.randomUUID(), revision:new Date().toISOString(), exam:'Synthetic programming exam', question:32};
  let writes = 0;
  await page.route('**/api/grading/jobs/**', async route => {
    if (route.request().method() === 'POST') {
      expect(route.request().postDataJSON()).toEqual({job:job.job, revision:job.revision});
      writes++;
      await route.fulfill({status:202,json:{status:'queued'}});
    } else {
      await route.fulfill({json:{counts:{queued:writes,running:0,failed:1-writes},pages:1,items:writes ? [] : [job]}});
    }
  });
  await page.goto((process.env.E2E_SUBPATH || '') + '/settings');
  await page.getByText('Advanced maintenance', {exact:true}).click();
  const queue = page.getByRole('region', {name:'Program grading queue'});
  await expect(queue).toContainText(job.exam);
  await queue.getByRole('button', {name:'Retry grading'}).click();
  await queue.getByRole('button', {name:'Cancel'}).click();
  expect(writes).toBe(0);
  await queue.getByRole('button', {name:'Retry grading'}).click();
  await queue.getByRole('button', {name:'Confirm retry'}).click();
  await expect(queue).toContainText('1 queued, 0 running, 0 failed');
  await expect(queue).not.toContainText(job.exam);
  expect(writes).toBe(1);
  expect(await queue.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
});

test('a failed readiness check can be retried independently from the grading queue', async ({page}) => {
  await login(page);
  let unavailable = true;
  let retries = 0;
  await page.route('**/api/readiness/', route => {
    if (unavailable) return route.fulfill({status:503, json:{detail:'Checks unavailable'}});
    retries++;
    return route.continue();
  });
  await page.goto((process.env.E2E_SUBPATH || '') + '/settings');
  await page.getByText('Advanced maintenance', {exact:true}).click();
  const readiness = page.getByRole('region', {name:'Deployment readiness'});
  await expect(readiness).toContainText('Checks unavailable');
  await expect(page.getByRole('region', {name:'Program grading queue'}).getByRole('status')).toContainText('queued');
  unavailable = false;
  await readiness.getByRole('button', {name:'Try again'}).click();
  await expect(readiness.locator('.readiness-check').first()).toBeVisible();
  await expect(readiness).not.toContainText('Checks unavailable');
  expect(retries).toBe(1);
});
