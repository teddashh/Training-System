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
    await expect.poll(() => requested).toBe(true);
    await expect(page.locator('#root')).toBeEmpty();
  } finally {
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
  await page.route(address => languageModule(address, 'es'), route => route.abort());
  await page.getByRole('combobox', { name: 'Interface language', exact: true }).selectOption('es');
  await expect(page.getByRole('alert')).toHaveText(failure);
  await expect(page.locator('html')).toHaveAttribute('lang', 'en');
  expect(await page.evaluate(() => localStorage.getItem('training-language'))).toBe('en');
  await expect(page.getByRole('heading', { name: 'My Training', exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Reload page', exact: true })).toBeVisible();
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
