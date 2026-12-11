import { expect, test, type Page } from '@playwright/test';

const url = (path: string) => (process.env.E2E_SUBPATH || '') + path;
const failure = 'This page could not be loaded. Please try again.';
function languageModule(address: URL, locale: string) {
  const path = decodeURIComponent(address.pathname);
  return path.endsWith(`virtual:training-language/${locale}`) || new RegExp(`/assets/${locale}-[^/]+\\.js$`).test(path);
}
async function session(page: Page, languages = ['en', 'zh-TW', 'es']) {
  await page.route('**/api/**', route => {
    const path = new URL(route.request().url()).pathname;
    return route.fulfill({ json: path.endsWith('/auth/session/')
    ? { languages, entra_enabled: false, user: { id: 901, username: 'loading-manager', display_name: 'Loading Manager',
      role: 'admin', email: 'loading@example.test', department: '', employee_id: null, employment: 'employee',
      access: { courses: 'all', exams: 'all', results: 'all', assign: true, invitations: true, system_admin: true,
        people: true, scorm_upload: true, scorm_source: true } } }
    : path.endsWith('/users/') ? { results: [], total: 0, page: 1, page_size: 50, departments: [] } : [] });
  });
}

test('a fixed Spanish session waits for its catalogue before showing the first screen', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('training-language', 'zh-TW'));
  await session(page, ['es']);
  let releaseSession!: () => void;
  const heldSession = new Promise<void>(resolve => { releaseSession = resolve; });
  await page.route('**/api/auth/session/', async route => {
    await heldSession;
    await route.fallback();
  });
  let release!: () => void;
  const held = new Promise<void>(resolve => { release = resolve; });
  let requested = false;
  const unwanted: string[] = [];
  page.on('request', request => {
    if (['en', 'zh-TW'].some(locale => languageModule(new URL(request.url()), locale))) unwanted.push(request.url());
  });
  await page.route(address => languageModule(address, 'es'), async route => {
    requested = true;
    await held;
    await route.continue();
  });
  try {
    await page.goto(url('/my-training'), { waitUntil: 'domcontentloaded' });
    await expect(page.locator('#root .loading .spin')).toBeVisible();
    await expect(page.locator('#root')).toHaveText('');
    releaseSession();
    await expect.poll(() => requested).toBe(true);
    await expect(page.locator('#root .loading .spin')).toBeVisible();
    await expect(page.locator('#root')).toHaveText('');
  } finally {
    releaseSession();
    release();
  }
  await expect(page.locator('html')).toHaveAttribute('lang', 'es');
  await expect(page.locator('#main-content h1')).toBeVisible();
  await expect(page.locator('.language-picker')).toHaveCount(0);
  expect(unwanted).toEqual([]);
});

test('a refused language switch keeps the current screen and offers recovery', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('training-language', 'en'));
  await session(page);
  await page.goto(url('/my-training'));
  await expect(page.getByRole('heading', { name: 'My Training', exact: true })).toBeVisible();
  await page.getByRole('textbox', { name: 'Search everything', exact: true }).fill('Unsaved search');
  await page.route(address => languageModule(address, 'es'), route => route.abort());
  await page.getByRole('combobox', { name: 'Interface language', exact: true }).selectOption('es');
  await expect(page.getByRole('alert')).toHaveText(failure);
  await expect(page.locator('html')).toHaveAttribute('lang', 'en');
  expect(await page.evaluate(() => localStorage.getItem('training-language'))).toBe('en');
  await expect(page.getByRole('heading', { name: 'My Training', exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Reload page', exact: true })).toBeVisible();
  await page.getByRole('dialog', { name: 'Interface language', exact: true }).getByRole('button', { name: 'Close', exact: true }).click();
  await expect(page.getByRole('textbox', { name: 'Search everything', exact: true })).toHaveValue('Unsaved search');
});

test('a settings refresh with an unavailable required language preserves the current localized screen', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('training-language', 'es'));
  const languages = ['en', 'zh-TW', 'es'];
  await session(page, languages);
  await page.goto(url('/my-training'));
  await expect(page.locator('html')).toHaveAttribute('lang', 'es');
  await expect(page.locator('#main-content h1')).toBeVisible();
  const heading = await page.locator('#main-content h1').innerText();
  await page.route(address => languageModule(address, 'en'), route => route.abort());
  languages.splice(0, languages.length, 'en');
  await page.evaluate(() => window.dispatchEvent(new Event('training-settings')));
  await expect(page.getByRole('alert')).toHaveText('No se pudo cargar esta página. Inténtelo de nuevo.');
  await expect(page.locator('html')).toHaveAttribute('lang', 'es');
  expect(await page.evaluate(() => localStorage.getItem('training-language'))).toBe('es');
  await expect(page.locator('#main-content h1')).toHaveText(heading);
  await expect(page.getByRole('button', { name: 'Volver a cargar la página', exact: true })).toBeVisible();
});

test('the password dialog opens without a page download and restores focus to the profile button', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('training-language', 'en'));
  await session(page);
  await page.goto(url('/my-training'));
  await expect(page.getByRole('heading', { name: 'My Training', exact: true })).toBeVisible();
  const downloads: string[] = [];
  await page.route(address => /\.(?:tsx?|js)$/.test(address.pathname), route => {
    downloads.push(route.request().url());
    return route.abort();
  });
  const profile = page.getByRole('button', { name: /Loading Manager/ });
  await profile.click();
  await page.getByRole('button', { name: 'Change password', exact: true }).click();
  const dialog = page.getByRole('dialog', { name: 'Change password', exact: true });
  await expect(dialog).toBeVisible();
  await expect(dialog.getByLabel('Current password', { exact: true })).toBeVisible();
  await expect(page.locator('#main-content .loading')).toHaveCount(0);
  await dialog.getByRole('button', { name: 'Close', exact: true }).click();
  await expect(dialog).toHaveCount(0);
  await expect(profile).toBeFocused();
  expect(downloads).toEqual([]);
});

test('an initial catalogue failure uses the server-selected recovery language', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('training-language', 'zh-TW'));
  await session(page, ['es']);
  await page.route(address => languageModule(address, 'es'), route => route.abort());
  await page.goto(url('/my-training'));
  await expect(page.getByRole('alert')).toHaveText('No se pudo cargar esta página. Inténtelo de nuevo.');
  await expect(page.getByRole('button', { name: 'Volver a cargar la página', exact: true })).toBeVisible();
});

test('an unavailable management module shows a readable reload action', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('training-language', 'en'));
  await session(page);
  await page.goto(url('/my-training'));
  await expect(page.getByRole('heading', { name: 'My Training', exact: true })).toBeVisible();
  const managementModule = (address: URL) => /\/src\/Management\.tsx$|\/assets\/Management-[^/]+\.js$/.test(address.pathname);
  await page.route(managementModule, route => route.abort());
  await page.getByRole('navigation', { name: 'Main navigation', exact: true }).getByRole('link', { name: 'People', exact: true }).click();
  await expect(page.getByRole('alert')).toHaveText(failure);
  await expect(page.getByRole('button', { name: 'Reload page', exact: true })).toBeVisible();
  await page.unroute(managementModule);
  await page.getByRole('button', { name: 'Reload page', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'People', exact: true })).toBeVisible();
  await expect(page.getByRole('alert')).toHaveCount(0);
});
