import { expect, test } from '@playwright/test';
import { csrfHeaders, login, post } from './exam-helpers';

const base = process.env.E2E_SUBPATH || '';

test('course owners delegate subjects without giving teachers publication or assistant editing rights', async ({ page, browser }) => {
  test.setTimeout(180_000);
  page.setDefaultTimeout(12_000);
  const stamp = Date.now();
  await login(page);
  const password = crypto.randomUUID() + 'Aa5!';
  const name = 'Tutor ' + stamp;
  const email = 'tutor-' + stamp + '@example.com';
  await post(page, 'users/', { username: 'tutor-' + stamp, display_name: name, email, password, role: 'instructor' });
  const title = 'Lab induction ' + stamp;
  await post(page, 'courses/', { title, published: false, blocks: [] });
  await page.goto(base + '/authoring');
  const search = page.getByRole('textbox', { name: 'Search courses' });
  await page.locator('.training-row').first().waitFor({ timeout: 20_000 });
  if (await search.isVisible()) await search.fill(title);
  const course = page.locator('.training-row').filter({ hasText: title });
  await course.locator('summary').click();
  await course.getByRole('button', { name: 'Teaching team' }).click();
  const team = page.getByRole('dialog', { name: 'Teaching team' });
  await team.getByLabel('Subject name').fill('Lab procedure');
  await team.getByRole('button', { name: 'Add subject' }).click();
  const subject = team.getByRole('checkbox', { name: 'Lab procedure' });
  await team.getByRole('textbox', { name: 'Find teaching staff' }).fill(name);
  await team.getByRole('radio', { name: new RegExp(name) }).check();
  await subject.check();
  await team.getByLabel('Subject name').fill('Pending subject');
  await team.getByRole('button', { name: 'Save assignment' }).click();
  const member = team.locator('.teaching-member').filter({ hasText: name });
  await expect(member).toContainText('Instructor');
  await expect(member).toContainText('Lab procedure');
  await expect(team.getByLabel('Subject name')).toHaveValue('Pending subject');
  for (const width of [390, 1440]) {
    await page.setViewportSize({ width, height: 844 });
    expect(await team.evaluate(node => node.scrollWidth - node.clientWidth)).toBeLessThanOrEqual(1);
  }
  const staff = await browser.newPage({ baseURL: new URL(page.url()).origin, viewport: { width: 390, height: 844 } });
  staff.setDefaultTimeout(12_000);
  try {
    await login(staff, email, password);
    await staff.goto(base + '/authoring');
    const duties = staff.getByRole('button', { name: 'My teaching assignments' });
    await duties.click();
    const own = staff.getByRole('dialog', { name: 'My teaching assignments' });
    await expect(own).toContainText(title);
    await expect(staff.locator('.training-row').filter({ hasText: title })).toHaveCount(0);
    await own.getByLabel('Teaching plan').fill('Bring safety glasses');
    await own.getByRole('button', { name: 'Save plan' }).click();
    await expect(own.getByRole('status')).toContainText('Plan saved');
    await staff.keyboard.press('Escape');
    await member.getByRole('button', { name: 'Edit' }).click();
    await team.getByRole('combobox', { name: 'Teaching role' }).selectOption('assistant');
    const save = team.getByRole('button', { name: 'Save assignment' });
    await save.click();
    await expect(team).toContainText('The teaching team changed.');
    await team.getByRole('button', { name: 'Reload' }).click();
    await expect(team).toContainText('Bring safety glasses');
    await expect(team.getByLabel('Subject name')).toHaveValue('Pending subject');
    await member.getByRole('button', { name: 'Edit' }).click();
    await team.getByRole('combobox', { name: 'Teaching role' }).selectOption('assistant');
    await save.click();
    await expect(member).toContainText('Teaching assistant');
    await duties.click();
    await expect(own).toContainText('Bring safety glasses');
    await expect(own.getByRole('button', { name: 'Save plan' })).toHaveCount(0);
    await staff.keyboard.press('Escape');
    page.once('dialog', async dialog => dialog.accept());
    await member.getByRole('button', { name: 'Remove' }).click();
    await expect(member).toHaveCount(0);
    await duties.click();
    await expect(own).toContainText('No teaching assignments.');
  } finally { await staff.close(); }
});

test('assistants take individual roll call for an assigned session without access to bulk marks or exports', async ({ page, browser }) => {
  test.setTimeout(120_000);
  await login(page);
  const now = Date.now();
  const password = crypto.randomUUID() + 'Bb2!';
  const email = 'assistant-' + now + '@example.com';
  const assistant = await post<{id: number}>(page, 'users/', {
    username: 'assistant-' + now, display_name: 'Tutor ' + now, email, password, role: 'training_scheduler',
  });
  const course = await post<{id: number}>(page, 'courses/', {
    title: 'Practical lab ' + now, published: true, venue: 'onsite', delivery_mode: 'scheduled',
  });
  const path = 'courses/' + course.id + '/';
  const session = await post<{id: number; revision: number}>(page, path + 'sessions/', {
    title: 'Assembly', location: 'Lab A', capacity: 20,
    starts_at: new Date(now + 86400_000).toISOString(), ends_at: new Date(now + 90000_000).toISOString(),
  });
  await post(page, path + 'roster/', { session: session.id, text: 'learner1@example.com\n' + email, notify: false });
  const endpoint = base + '/api/' + path + 'sessions/' + session.id + '/';
  const changed = await page.request.patch(endpoint, { headers: await csrfHeaders(page), data: {
    starts_at: new Date(now - 3600_000).toISOString(), ends_at: new Date(now + 3600_000).toISOString(),
    revision: session.revision,
  } });
  expect(changed.status()).toBe(200);
  await post(page, path + 'teaching-team/', {action: 'assign', revision: 0, user: assistant.id, role: 'assistant'});
  const staff = await browser.newPage({ baseURL: new URL(page.url()).origin, viewport: { width: 390, height: 844 } });
  try {
    await login(staff, email, password);
    await staff.goto(base + '/authoring');
    await staff.getByRole('button', { name: 'My teaching assignments' }).click();
    const duty = staff.getByRole('dialog', { name: 'My teaching assignments' });
    await duty.getByRole('button', { name: 'Attendance' }).click();
    await expect(duty.locator('.attendance-list li')).toHaveCount(1);
    await expect(duty.locator('.attendance-files')).toHaveCount(0);
    await expect(duty.getByRole('button', { name: 'Mark all present' })).toHaveCount(0);
    const present = duty.locator('.attendance-list li').getByRole('button', { name: 'Present' });
    await present.click();
    await expect(present).toHaveAttribute('aria-pressed', 'true');
    const result = await (await page.request.get(endpoint + 'attendance/')).json();
    expect(result.counts).toEqual({present: 1, absent: 0, no_record: 1});
    expect((await staff.request.get(endpoint + 'export/?kind=attendance')).status()).toBe(403);
  } finally { await staff.close(); }
});
