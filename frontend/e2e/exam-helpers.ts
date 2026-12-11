import { test, expect, type Page, type Request, type Response } from "@playwright/test";
import type { OptionValues } from "../src/options";

const url = (path: string) => (process.env.E2E_SUBPATH || "") + path;

// APIRequestContext does not supply the browser's Origin automatically. The
// production ingress forwards HTTPS to Django even in the local HTTP harness.
export async function csrfHeaders(page: Page) {
  const csrf = (await page.context().cookies()).find(cookie => /^(?:__Host-)?training_csrf$/.test(cookie.name));
  expect(csrf, "Session request must install the CSRF cookie before API writes").toBeDefined();
  return { "X-CSRFToken": csrf!.value, Origin: new URL(page.url()).origin };
}

export async function waitForThrottle(responses: Response[], retry: number) {
  const throttled = responses.filter((response) => response.status() === 429);
  if (!throttled.length) {
    for (const response of responses) expect(response.status()).toBe(200);
    return false;
  }
  let seconds = 0;
  for (const response of throttled) {
    const wait = Number(response.headers()["retry-after"]);
    expect(wait).toBeGreaterThan(0);
    expect(wait).toBeLessThanOrEqual(60);
    seconds = Math.max(seconds, wait);
  }
  expect(
    retry,
    "Request remained throttled after bounded retries",
  ).toBeLessThan(3);
  const delay = (seconds + 1) * 1000;
  test.setTimeout(test.info().timeout + delay);
  await new Promise((resolve) => setTimeout(resolve, delay));
  return true;
}

export async function login(page: Page, identifier = "admin@example.com", password = process.env.DEMO_PASSWORD || "Demo-Training-2026!") {
  // Real limits remain enabled. StrictMode issues two startup requests: inspect
  // both, since one can succeed while the other exhausts the remaining allowance.
  const sessions: Promise<Response | null>[] = [];
  const collect = (request: Request) => {
    if (new URL(request.url()).pathname === url("/api/auth/session/"))
      sessions.push(request.response());
  };
  page.on("request", collect);
  try {
    for (let retry = 0; retry < 4; retry++) {
      sessions.length = 0;
      const first = page.waitForResponse(
        (response) => new URL(response.url()).pathname === url("/api/auth/session/"),
      );
      await page.goto(url("/"));
      await first;
      const responses = await Promise.all(sessions);
      for (const response of responses) expect(response).not.toBeNull();
      if (!(await waitForThrottle(responses as Response[], retry))) break;
    }
  } finally {
    page.off("request", collect);
  }
  await page
    .getByLabel("Email, username or employee ID")
    .fill(identifier);
  await page
    .getByLabel("Password", { exact: true })
    .fill(password);
  for (let retry = 0; retry < 4; retry++) {
    const response = page.waitForResponse(
      (response) => new URL(response.url()).pathname === url("/api/auth/login/"),
    );
    await page
      .getByRole("button", { name: "Sign in to workspace", exact: true })
      .click();
    if (!(await waitForThrottle([await response], retry))) break;
  }
  await expect(
    page.locator("header.topbar"),
  ).toBeVisible();
}
// Site options apply to everyone: a spec that changes one restores it in `finally`, then reloads the page.
export async function setOptions(page: Page, values: Partial<OptionValues>) {
  const response = await page.request.put(url("/api/settings/options/"), { headers: await csrfHeaders(page), data: values });
  expect(response.status()).toBe(200);
}
// Test API helpers retain capabilities in the test process only; player entry uses the real start UI.
const testRuns = new WeakMap<Page, Map<string, string>>();
export async function post<T>(page: Page, path: string, data: unknown): Promise<T> {
  const id = /^attempts\/([^/]+)\/$/.exec(path)?.[1];
  const run = id ? testRuns.get(page)?.get(id) : undefined;
  const result = await page.evaluate(async ({path, data, run, apiBase}) => {
    const csrf = document.cookie.split('; ').find(v => /^(?:__Host-)?training_csrf=/.test(v))?.split('=')[1] || '';
    const headers: Record<string,string> = {'Content-Type':'application/json', 'X-CSRFToken':decodeURIComponent(csrf)};
    if (run) headers['X-Attempt-Run'] = run;
    if (/^attempts\/[^/]+\/$/.test(path) && data && typeof data === 'object' && !('answer_revision' in data)) {
      const saved = await (await fetch(apiBase+path,{headers})).json();
      data = {answer_revision:saved.answer_revision, ...data};
    }
    const response = await fetch(apiBase+path,{method:'POST',headers,body:JSON.stringify(data)});
    if (!response.ok) throw new Error(await response.text());
    return response.json();
  }, {path,data,run,apiBase: url("/api/")});
  if (typeof result.run === 'string') {
    if (!testRuns.has(page)) testRuns.set(page,new Map());
    testRuns.get(page)!.set(result.id,result.run);
  }
  return result as T;
}
export async function startInPlayer<T>(page: Page, exam: number): Promise<T> {
  await page.goto(url(`/exams?exam=${exam}&action=start`));
  const response = page.waitForResponse(r => r.url().endsWith(`/exams/${exam}/start/`) && r.request().method() === 'POST');
  await page.getByRole('dialog', {name:'Exam instructions',exact:true})
    .getByRole('button',{name:/^(Start exam|Retake|Resume)$/}).click();
  const result = await (await response).json();
  if (!testRuns.has(page)) testRuns.set(page,new Map());
  testRuns.get(page)!.set(result.id,result.run);
  await expect(page).toHaveURL(/\/attempt\//);
  return result as T;
}
export async function leavePlayer(page: Page) {
  await page.getByRole('button',{name:'Leave',exact:true}).click();
  await page.getByRole('dialog',{name:'Exit without submitting?',exact:true})
    .getByRole('button',{name:'Leave',exact:true}).click();
}
