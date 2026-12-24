import {expect, test} from '@playwright/test';
import {login, post} from './exam-helpers';

test('profile preferences and learner view survive reloads without changing the account', async ({page}) => {
  test.setTimeout(100000);
  await login(page);
  const session = () => page.evaluate(async () =>
    (await (await fetch(location.pathname.split('/my-training')[0].replace(/\/$/,'') + '/api/auth/session/')).json()).user);
  await page.goto((process.env.E2E_SUBPATH || '') + '/my-training');
  const original = await session();
  const menu = page.locator('.profile-button');
  const open = async () => {
    await menu.click();
    await page.getByRole('button',{name:'My profile',exact:true}).click({timeout:8000});
    return page.getByRole('dialog',{name:'My profile',exact:true});
  };
  let dialog = await open();
  if (original.can_edit_name) {
    const changed = page.waitForRequest(r=>r.method()==='PATCH' && r.url().endsWith('/api/auth/profile/'));
    await dialog.getByLabel('Display name',{exact:true}).fill('Profile sample');
    await dialog.getByRole('button',{name:'Save profile'}).click();
    await expect(dialog).toBeHidden();
    expect((await changed).postDataJSON()).toEqual({display_name:'Profile sample'});
    dialog = await open();
  } else await expect(dialog.getByLabel('Display name',{exact:true})).toBeDisabled();
  await dialog.getByLabel('Display time zone',{exact:true}).fill('Asia/Taipei');
  await dialog.getByRole('button',{name:'Save profile'}).click();
  await expect(dialog).toBeHidden();
  if (original.can_edit_name) await expect(menu).toContainText('Profile sample');
  await menu.click();
  await page.getByRole('button',{name:'Switch to learner view'}).click();
  await expect(page.getByRole('button',{name:'Return to staff view'})).toBeVisible();
  await page.reload();
  const student = await session();
  expect(student.id).toBe(original.id);
  expect(student.access.system_admin).toBe(false);
  expect(student.time_zone).toBe('Asia/Taipei');
  expect(student.learner_view).toBe(true);
  await page.setViewportSize({width:375,height:820});
  await expect(page.getByRole('button',{name:'Return to staff view'})).toBeVisible();
  expect(await page.evaluate(()=>document.documentElement.scrollWidth <= innerWidth)).toBeTruthy();
  await page.getByRole('button',{name:'Return to staff view'}).click();
  await expect(page.getByRole('button',{name:'Return to staff view'})).toHaveCount(0);
  expect((await session()).access.system_admin).toBe(true);
  const restored = await open();
  if (original.can_edit_name) await restored.getByLabel('Display name',{exact:true}).fill(original.display_name);
  await restored.getByLabel('Display time zone',{exact:true}).fill(original.time_zone || '');
  await restored.getByRole('button',{name:'Save profile'}).click();
  await expect(restored).toBeHidden();
});

// Django's file backend appends deliveries separated by a line of 79 dashes.
function mailboxProofs(file: string, codes: Map<string, string>) {
  for (const message of file.split(/^-{79}\r?$/m)) {
    const address = message.match(/^To: ([^\r\n]+)/m)?.[1].trim();
    const code = message.match(/account email is (\d{6})/)?.[1];
    if (address && code) codes.set(address, code);
  }
}

test('each proof belongs to the recipient of its own message in a shared mail file', () => {
  const codes = new Map<string, string>();
  const data = ['old', 'new'].map((name, i) =>
    'To: ' + name + '@example.test\r\n\r\nYour code for changing the account email is ' + String(i).repeat(6) + '.\r\n'
  );
  mailboxProofs(data.join('-'.repeat(79) + '\n'), codes);
  expect(codes.size).toBe(2);
  expect(codes.get('old@example.test') === '0'.repeat(6)).toBe(true);
  expect(codes.get('new@example.test') === '1'.repeat(6)).toBe(true);
});

test('a personal mailbox change needs both proofs and survives a fresh sign-in', async ({page,browser}) => {
  test.skip(!process.env.TEST_EMAIL_DIR, 'Requires the test-only file email backend.');
  test.setTimeout(110000);
  const {randomUUID,randomBytes} = await import('node:crypto');
  const {readFile,readdir} = await import('node:fs/promises');
  const {join} = await import('node:path');
  const username = 'mail-' + randomUUID();
  const password = randomBytes(24).toString('base64url') + '!Az9';
  const before = username + '@example.test', after = username + '-new@example.test';
  await login(page);
  await post(page,'users/',{username,email:before,password,role:'learner'});
  const context = await browser.newContext({baseURL:new URL(page.url()).origin});
  try {
    const learner = await context.newPage();
    await login(learner,username,password);
    const openProfile = async () => {
      await learner.locator('.profile-button').click();
      await learner.getByRole('button',{name:'My profile',exact:true}).click();
      return learner.getByRole('dialog',{name:'My profile',exact:true});
    };
    const dialog = await openProfile();
    const change = dialog.getByRole('button',{name:'Change email'});
    if (await dialog.getByLabel('Display name',{exact:true}).isDisabled()) {
      await expect(change).toHaveCount(0);
      return;
    }
    await change.click();
    await dialog.getByLabel('New email address',{exact:true}).fill(after);
    await dialog.getByRole('button',{name:'Send verification codes'}).click();
    await expect(dialog.getByLabel('Code sent to current email')).toBeVisible();
    const codes = new Map<string,string>();
    await expect.poll(async () => {
      for (const file of await readdir(process.env.TEST_EMAIL_DIR!)) {
        mailboxProofs(await readFile(join(process.env.TEST_EMAIL_DIR!,file),'utf8'), codes);
      }
      return Number(codes.has(before)) + Number(codes.has(after));
    }).toBe(2);
    await dialog.getByLabel('Code sent to current email').fill(codes.get(before)!);
    await dialog.getByLabel('Code sent to new email').fill(codes.get(after)!);
    await dialog.getByRole('button',{name:'Verify and change email'}).click();
    await expect(dialog).toBeHidden();
    await context.clearCookies();
    await login(learner,after,password);
    await expect(await openProfile()).toContainText(after);
  } finally {
    await context.close();
  }
});
