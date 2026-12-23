import { expect, test } from '@playwright/test';
import { login, post } from './exam-helpers';

const path = (route: string) => (process.env.E2E_SUBPATH || '') + route;

test('approved learner discussion, anonymous replies, moderation and personal announcement inbox', async ({page, browser}) => {
  test.setTimeout(150000);
  await login(page);
  const username = 'forum-' + Date.now(), email = username + '@example.com';
  const password = crypto.randomUUID() + 'Ab4!';
  await post(page, 'users/', {username, email, password, display_name: 'Learner identity', role: 'learner'});
  const course = await post<{id: number}>(page, 'courses/', {
    title: username, published: true, blocks: [
      {type: 'heading', text: 'Opening check'}, {type: 'text', text: 'Read the list.'},
    ],
  });
  const learner = await browser.newPage({baseURL: new URL(page.url()).origin, viewport: {width: 390, height: 844}});
  try {
    await login(learner, email, password);
    await post(learner, `courses/${course.id}/complete/`, {});
    await learner.goto(path('/my-training'));
    await learner.getByRole('button', {name: 'Course community', exact: true}).click({timeout: 10000});
    const mine = learner.getByRole('dialog', {name: 'Course community'});
    await mine.getByLabel('Discussion area').selectOption({label: 'Opening check'});
    await mine.getByLabel('Subject', {exact: true}).fill('Where do we meet?');
    await mine.getByLabel('Message', {exact: true}).fill('Please share the check-in point.');
    await mine.getByLabel('Post anonymously').check();
    await mine.getByRole('button', {name: 'Post topic'}).click();
    await expect(mine.getByText('Anonymous', {exact: true})).toBeVisible();
    await expect(mine.getByText('Learner identity')).toHaveCount(0);
    await page.goto(path('/authoring'));
    await page.getByLabel('More actions for ' + username, {exact: true}).click();
    await page.getByRole('button', {name: 'Course community'}).click();
    const managed = page.getByRole('dialog', {name: 'Course community'});
    await managed.getByLabel('Discussion area').selectOption({label: 'Opening check'});
    await managed.getByRole('button', {name: 'Where do we meet?'}).click();
    await expect(managed.locator('article strong')).toHaveText('Where do we meet?');
    await expect(managed.getByText('Learner identity')).toHaveCount(0);
    await managed.getByLabel('Message', {exact: true}).fill('At the front desk.');
    await managed.getByLabel('Post anonymously').check();
    await expect(managed.getByLabel('Message', {exact: true})).toHaveValue('At the front desk.');
    await managed.getByRole('button', {name: 'Post reply'}).click();
    const response = managed.locator('article').filter({hasText: 'At the front desk.'});
    await response.getByRole('button', {name: 'Hide', exact: true}).click();
    await response.getByRole('button', {name: 'Restore', exact: true}).click();
    await expect(response.getByRole('button', {name: 'Hide', exact: true})).toBeEnabled();
    await mine.getByRole('button', {name: 'Refresh', exact: true}).click();
    await expect(mine.getByText('At the front desk.')).toBeVisible();
    await expect(mine.getByText('Anonymous', {exact: true})).toHaveCount(2);
    await managed.getByRole('button', {name: 'Announcements', exact: true}).click();
    await managed.getByLabel('Subject', {exact: true}).fill('Arrival reminder');
    await managed.getByLabel('Message', {exact: true}).fill('Please arrive by 8:30.');
    await managed.getByRole('button', {name: 'Publish announcement'}).click();
    await expect(managed.getByText('Arrival reminder')).toBeVisible();
    await mine.getByRole('button', {name: 'Close', exact: true}).click();
    await learner.bringToFront();
    await learner.evaluate(() => window.dispatchEvent(new Event('focus')));
    await expect(learner.getByRole('button', {name: /Inbox.*1 unread/})).toBeVisible();
    await learner.goto(path('/my-training?inbox=1'));
    const inbox = learner.getByRole('dialog', {name: 'Inbox'});
    await expect(inbox.getByText('Arrival reminder')).toBeVisible();
    await inbox.getByRole('button', {name: 'Mark as read'}).click();
    await expect(inbox.getByRole('button', {name: 'Mark as unread'})).toBeVisible();
    await inbox.getByLabel('Unread only').check();
    await expect(inbox.getByText('Arrival reminder')).toHaveCount(0);
    await inbox.getByLabel('Unread only').uncheck();
    await inbox.getByRole('button', {name: 'Mark as unread'}).click();
    await expect(inbox.getByRole('button', {name: 'Mark as read'})).toBeVisible();
    expect(await inbox.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
    await managed.getByRole('button', {name: 'Withdraw', exact: true}).click();
    await managed.getByRole('button', {name: 'Confirm withdrawal'}).click();
    await expect(managed.getByText('Withdrawn')).toBeVisible();
    await learner.evaluate(() => window.dispatchEvent(new Event('focus')));
    await expect(inbox.getByText('Arrival reminder')).toHaveCount(0);
  } finally {
    await learner.close();
  }
});
