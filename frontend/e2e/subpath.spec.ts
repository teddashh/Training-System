import { readFileSync } from 'node:fs';
const brand = JSON.parse(readFileSync(new URL(`../../shared/brand/${process.env.BRAND || 'default'}/brand.json`, import.meta.url), 'utf8'));
import { login, post, csrfHeaders } from "./exam-helpers";
import { materialPdf } from "../demo/materialPdf";
import { navigateArea } from "./navigation";
import { courseAssessmentsWorkflow } from "./course-assessments";
import { uploadGuestFigure, expectFigureLoaded } from "./figures";
import { libraryWorkflow } from "./library";
import { roundsSessionsWorkflow } from "./rounds-sessions";
import { learningViewport } from "./learning";
import { contentWorkflow } from "./content";
import { managementWorkflow, peopleManagementWorkflow } from "./administration";
import { expect, test as base, type Browser, type BrowserContext, type Page, type Request, type Response } from "@playwright/test";

const mount = process.env.E2E_SUBPATH || "";
const url = (path: string) => mount + path;

function watchMount(context: BrowserContext, escaped: Set<string>, origin: string) {
  const check = (address: string) => {
    const target = new URL(address);
    if (!['http:', 'https:'].includes(target.protocol)) return;
    if (target.origin !== origin || !(target.pathname === mount || target.pathname.startsWith(mount + '/'))) {
      // Never include invitation fragments, launch tickets or query capabilities.
      escaped.add(target.origin + target.pathname);
    }
  };
  context.on('request', request => check(request.url()));
  const watchPage = (page: Page) => page.on('framenavigated', frame => check(frame.url()));
  context.on('page', watchPage);
  for (const page of context.pages()) watchPage(page);
}

const test = base.extend<{ escaped: Set<string>; mountedBrowser: Browser }>({
  escaped: async ({}, use) => { await use(new Set()); },
  context: async ({ context, escaped, baseURL }, use) => {
    watchMount(context, escaped, new URL(baseURL!).origin);
    await use(context);
  },
  mountedBrowser: async ({ browser, escaped, baseURL }, use) => {
    // The imported workflows create fresh learner/editor contexts. Observe those
    // too, including their popups and nested content frames, before navigation.
    const tracked = new Proxy(browser, {
      get(target, property) {
        if (property === 'newContext') return async (...args: Parameters<Browser['newContext']>) => {
          const context = await target.newContext(...args);
          // Raw browser contexts do not inherit Playwright's test.use timeouts.
          context.setDefaultTimeout(5000);
          context.setDefaultNavigationTimeout(30000);
          watchMount(context, escaped, new URL(baseURL!).origin);
          return context;
        };
        const value = Reflect.get(target, property, target);
        return typeof value === 'function' ? value.bind(target) : value;
      },
    });
    await use(tracked);
  },
});
// Missing controls should fail like expect(...).toBeVisible(), not consume the
// full workflow timeout. Keep navigation's separate, normal 30-second budget.
test.use({ actionTimeout: 5000, navigationTimeout: 30000 });
test.skip(!mount, "Run against a build mounted at E2E_SUBPATH, e.g. /training.");
test.afterEach(async ({ escaped }) => {
  expect([...escaped], 'All browser requests and frame/navigation URLs must stay under the mount').toEqual([]);
});

test("mounted organizer opens a nonblank view-only PDF through nginx", async ({ page }) => {
  await login(page);
  const stamp = Date.now(), materialTitle = `Mounted reference ${stamp}`;
  const course = await post<{ id: number }>(page, 'courses/', {
    title: `Mounted materials ${stamp}`, published: true, delivery_mode: 'scheduled', venue: 'online',
  });
  await post(page, `courses/${course.id}/sessions/`, {
    title: `Workshop ${stamp}`, starts_at: new Date(Date.now() + 86400000).toISOString(),
    ends_at: new Date(Date.now() + 90000000).toISOString(), capacity: 30,
  });
  const uploaded = await page.request.post(url(`/api/courses/${course.id}/materials/`), {
    headers: await csrfHeaders(page),
    multipart: {
      title: materialTitle, access: 'view', timing: 'always',
      file: { name: 'reference.pdf', mimeType: 'application/pdf', buffer: Buffer.from(materialPdf()) },
    },
  });
  expect(uploaded.status()).toBe(201);
  await page.goto(url(`/authoring/${course.id}?settings=1`));
  const row = page.locator('.materials-section .material-row').filter({ hasText: materialTitle });
  await expect(row.getByRole('combobox', { name: 'Access', exact: true })).toHaveValue('view');
  const opener = row.getByRole('button', { name: materialTitle, exact: true });
  await expect(opener).toBeVisible();
  const responses: Response[] = [], saves: string[] = [];
  const collect = (response: Response) => responses.push(response);
  const collectSave = (request: Request) => { if (request.method() === 'PATCH') saves.push(new URL(request.url()).pathname); };
  page.on('response', collect);
  page.on('request', collectSave);
  try {
    await opener.click();
    const viewer = page.getByRole('dialog', { name: materialTitle, exact: true });
    await expect(viewer.locator('canvas').first()).toBeVisible();
    await expect.poll(() => page.evaluate(() => {
      const canvas = document.querySelector<HTMLCanvasElement>('.material-viewer canvas');
      if (!canvas || !canvas.width || !canvas.height) return false;
      // Sample a small thumbnail so white or still-transparent canvases fail.
      const sample = document.createElement('canvas');
      sample.width = 64;
      sample.height = 64;
      const context = sample.getContext('2d')!;
      context.drawImage(canvas, 0, 0, 64, 64);
      const pixels = context.getImageData(0, 0, 64, 64).data;
      for (let i = 0; i < pixels.length; i += 4) {
        if (pixels[i + 3] === 255 && Math.min(pixels[i], pixels[i + 1], pixels[i + 2]) < 250) return true;
      }
      return false;
    })).toBe(true);
    expect(responses.length).toBeGreaterThan(0);
    expect(responses.filter(response => new URL(response.url()).pathname.endsWith('.mjs'))
      .map(response => new URL(response.url()).pathname), 'Viewer must request emitted .js assets').toEqual([]);
    expect(responses.filter(response => response.status() >= 400)
      .map(response => ({ path: new URL(response.url()).pathname, status: response.status() }))).toEqual([]);
    expect(saves, 'Opening a material must not submit the settings form').toEqual([]);
  } finally {
    page.off('response', collect);
    page.off('request', collectSave);
  }
});

test("mounted navigation, refresh, exports, admin and guest links stay under the prefix", async ({ page, mountedBrowser: browser }) => {
  test.setTimeout(300000);
  await login(page);
  await expect(page).toHaveTitle(`${brand.organization} · Enterprise learning platform`);
  await expect(page.getByAltText(brand.logo_alt)).toBeVisible();
  expect(await page.getByAltText(brand.logo_alt).evaluate((image: HTMLImageElement) => image.complete && image.naturalWidth > 0)).toBe(true);
  await navigateArea(page, "My Training");
  const exams = page.locator(".area-tabs").getByRole("link", { name: "Exams", exact: true });
  await expect(exams).toHaveAttribute("href", url("/my-exams"));
  await exams.click();
  await page.reload();
  await expect(page.getByRole("heading", { name: "My Exams", exact: true })).toBeVisible();
  await page.goto(url("/courses"));
  await page.reload();
  await expect(page.getByRole("heading", { name: "Courses", exact: true })).toBeVisible();
  const training = page.locator(".area-tabs").getByRole("link", { name: "Training", exact: true });
  await expect(training).toHaveAttribute("href", url("/my-training"));
  await expect(training).toHaveAttribute("aria-current", "page");
  await training.click();
  await page.reload();
  await expect(page.getByRole("heading", { name: "My Training", exact: true })).toBeVisible();
  await navigateArea(page, "Training");
  await expect(page.locator('.area-tabs').getByRole('link', { name: 'Trainings', exact: true })).toHaveAttribute('href', url('/authoring'));
  await expect(page.getByRole('heading', { name: 'Training', exact: true })).toBeVisible();
  await navigateArea(page, "Exams", "Guest invitations");
  await expect(page).toHaveURL(new RegExp(url('/invitations') + '$'));
  await navigateArea(page, "Settings", "Settings");
  await page.getByText("Advanced maintenance", { exact: true }).click();
  await expect(page.locator(`a[href="${url("/admin/data/")}"]`)).toBeVisible();
  const entry = await page.request.get(url("/admin/"), { maxRedirects: 0 });
  expect(entry.headers().location).toBe(url("/manage"));
  const admin = await page.request.get(url("/admin/data/"));
  expect(admin.ok()).toBeTruthy();
  expect(await admin.text()).toContain(url("/static/admin/css/base.css"));
  expect(await admin.text()).toContain(url("/static/brand/logo-horizontal.svg"));
  for (const asset of ["brand/logo-horizontal.svg", "brand/tokens.css", "training/admin-brand.css"]) {
    expect((await page.request.get(url("/static/" + asset))).ok()).toBeTruthy();
  }
  const stylesheet = await page.request.get(url("/static/admin/css/base.css"));
  expect(stylesheet.headers()["content-type"]).toContain("text/css");
  const csv = await page.request.get(url("/api/results/export/"));
  expect(csv.ok()).toBeTruthy();
  expect(csv.headers()["content-type"]).toContain("text/csv");
  await navigateArea(page, "Reports", "Results");
  const exportLink = page.getByRole('link', { name: 'Export results CSV', exact: true });
  await expect(exportLink).toHaveAttribute('href', new RegExp('^' + url('/api/results/export/')));
  const downloaded = page.waitForEvent('download');
  await exportLink.click();
  expect(await (await downloaded).failure()).toBeNull();
  const figure = await uploadGuestFigure(page, mount);
  const exam = await post<{ id: number }>(page, "exams/", {
    title: `Mounted figure assessment ${Date.now()}`, audience: 'invitation', published: true,
    questions: [{ description: "Which synthetic route is available?", type: "single",
      options: ["Route A", "Route B"], solution: [0], points: 10,
      figure, figure_alt: "Two synthetic network nodes" }],
  });
  const invitation = await post<{ url: string }>(page, "invitations/issue/", {
    exam: exam.id, key: `mount-${Date.now()}@example.test`, require_email_verification: false,
  });
  expect(new URL(invitation.url).origin).toBe(new URL(page.url()).origin);
  expect(new URL(invitation.url).pathname).toBe(url("/invite"));
  const guest = await browser.newContext();
  try {
    const tab = await guest.newPage();
    const exchanged = tab.waitForResponse(r => new URL(r.url()).pathname === url("/api/guest/exchange/"));
    await tab.goto(invitation.url);
    expect((await exchanged).status()).toBe(200);
    await expect(tab).not.toHaveURL(/#/);
    await tab.getByRole("button", { name: "Start exam", exact: true }).click();
    await expectFigureLoaded(tab, "Two synthetic network nodes");
    await expect(tab.getByRole("img", { name: "Two synthetic network nodes" }))
      .toHaveAttribute("src", url(`/api/question-figures/${figure}/`));
  } finally { await guest.close(); }
  await managementWorkflow(page, browser);
  await contentWorkflow(page, browser);
  await libraryWorkflow(page);
  await roundsSessionsWorkflow(page, browser);
  await peopleManagementWorkflow(page, browser);
  await courseAssessmentsWorkflow(page, browser);
});

test("mounted Training Content Studio publication and isolated SCORM resume use the prefixed API", async ({ page }) => {
  test.setTimeout(180000);
  await login(page);
  const title = `Mounted SCORM ${Date.now()}`;
  const course = await post<{ id: number }>(page, "courses/", { title, published: true, blocks: [] });
  await page.goto(url("/studio/#/app"));
  await page.getByRole("button", { name: /Try sample content/ }).click();
  await page.getByRole("button", { name: "Publish to course", exact: true }).filter({ visible: true }).click();
  await page.getByLabel("Course", { exact: true }).selectOption(String(course.id));
  const published = page.waitForResponse(r => new URL(r.url()).pathname === url(`/api/courses/${course.id}/upload/`) && r.request().method() === "POST");
  await page.getByRole('region', { name: 'Publish to course', exact: true })
    .getByRole("button", { name: "Publish to course", exact: true }).click();
  const upload = await published;
  expect(upload.status()).toBe(201);
  const packageInfo = await upload.json();
  await expect(page.getByRole('status').filter({ hasText: 'Published to' })).toBeVisible({ timeout: 20000 });
  const source = await page.request.get(url(`/api/courses/${course.id}/source/`));
  expect(source.ok()).toBeTruthy();
  expect(source.headers()["content-type"]).toBe("application/zip");
  await page.goto(url("/courses"));
  const card = page.locator("article").filter({ hasText: title });
  const contentRequests: { path: string; query: string; method: string }[] = [];
  page.on("request", request => {
    const target = new URL(request.url());
    if (target.pathname.endsWith("/content/launch")) contentRequests.push({ path: target.pathname, query: target.search, method: request.method() });
  });
  const launching = page.waitForResponse(r => new URL(r.url()).pathname === url(`/api/scorm/${packageInfo.id}/launch/`));
  await card.getByRole("button", { name: "Start learning", exact: true }).click();
  const launch = await (await launching).json();
  expect(typeof launch.ticket).toBe('string');
  expect(launch.url).toBe(new URL(url("/content/launch"), page.url()).href);
  expect(launch.origin).toBe(new URL(page.url()).origin);
  const player = page.frameLocator('iframe[title="SCORM course player"]').frameLocator("#sco");
  await player.getByRole("button", { name: /^Start course/ }).click();
  await expect(player.locator(".lesson-title")).toBeVisible();
  await learningViewport(page);
  const committed = page.waitForResponse(r => new URL(r.url()).pathname === url(`/api/scorm/${packageInfo.id}/commit/`) && r.request().method() === "POST");
  await page.getByRole("button", { name: "Save and close", exact: true }).click();
  expect((await committed).status()).toBe(200);
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await page.goto(url(`/courses?course=${course.id}&from=assignments`));
  await expect(player.locator(".lesson-title")).toBeVisible();
  await expect(player.getByRole('button', { name: /^Start course/ })).toHaveCount(0);
  const restored = await player.locator('body').evaluate(() => {
    const content = window as typeof window & { SCORM: { available(): boolean; getSuspend(): string } };
    return { connected: content.SCORM.available(), lesson: JSON.parse(content.SCORM.getSuspend()).l };
  });
  expect(restored).toEqual({ connected: true, lesson: 0 });
  await page.getByRole("button", { name: "Save and close", exact: true }).click();
  await expect(page).toHaveURL(new RegExp(mount + "/assignments$"));
  expect(contentRequests).toHaveLength(2);
  expect(contentRequests.every(request => request.path === url("/content/launch") && !request.query && request.method === "POST")).toBe(true);
});
