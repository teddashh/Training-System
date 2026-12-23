import { createHash } from "node:crypto";
import { readFile } from "node:fs/promises";
import { expect, test } from "@playwright/test";
import { login, post } from "./exam-helpers";
import { examAction } from "./navigation";

const route = (path: string) => (process.env.E2E_SUBPATH || "") + path;

test("publish SEB settings, verify preflight and enforce the page-bound session", async ({ page, browser }) => {
  test.setTimeout(120000);
  await login(page);
  const title = "Managed browser " + Date.now();
  const exam = await post<{id: number}>(page, "exams/", {
    title, published: true, style: "standard", duration_minutes: 10,
    questions: [{description: "Submit a report", type: "essay", points: 10, options: [], solution: [], allow_file_upload: true}],
  });
  await page.goto(route("/exams?view=library"));
  await examAction(page, title, "Safe Exam Browser");
  const dialog = page.getByRole("dialog", {name: "Safe Exam Browser", exact: true});
  const session = await page.request.get(route("/api/auth/session/"));
  if ((await session.json()).demo_mode) {
    await expect(dialog).toContainText("Never enter a Config Key here.");
    await expect(dialog.locator("input")).toHaveCount(0);
    return;
  }
  await dialog.getByLabel("Browser policy").selectOption("generated");
  await dialog.getByRole("button", {name: "Save browser policy"}).click();
  await expect(dialog).toHaveCount(0);
  const username = "seb-" + Date.now(), email = username + "@example.test", password = crypto.randomUUID() + "Aa4!";
  await post(page, "users/", {username, email, password, display_name: "Kiosk learner", role: "learner"});
  const learner = await browser.newPage({baseURL: new URL(page.url()).origin});
  learner.setDefaultTimeout(15000);
  try {
    await login(learner, email, password);
    await learner.goto(route("/exams?exam=" + exam.id + "&action=start"));
    const download = learner.waitForEvent("download");
    await learner.getByRole("link", {name: "Download exam settings (.seb)"}).click();
    const file = await download;
    expect(file.suggestedFilename()).toBe("exam-" + exam.id + ".seb");
    const xml = await readFile(await file.path(), "utf8");
    const profile = await learner.evaluate(settings => {
      const doc = new DOMParser().parseFromString(settings, "application/xml");
      const entries = Array.from(doc.querySelectorAll("dict > key")).map(key => {
        const value = key.nextElementSibling!;
        const scalar = value.tagName === "integer" ? Number(value.textContent) :
          value.tagName === "string" ? value.textContent : value.tagName === "true";
        return [key.textContent!, scalar] as const;
      });
      return Object.fromEntries(entries.sort(([a], [b]) => a.toLowerCase().localeCompare(b.toLowerCase())));
    }, xml);
    await learner.getByRole("button", {name: "Start exam", exact: true}).click();
    await expect(learner.getByRole("dialog").getByText("Open the current exam settings in Safe Exam Browser to continue.")).toBeVisible();
    const launch = new URL(String(profile.startURL));
    expect(launch.origin).toBe(new URL(page.url()).origin);
    expect(launch.pathname).toBe(route("/seb/" + exam.id));
    await learner.goto(launch.href);
    await learner.getByRole("button", {name: "Continue with an account"}).click();
    // Test-only stand-in for the client's documented page API. Never use deployed configuration.
    const mockKey = createHash("sha256").update(JSON.stringify(profile)).digest("hex");
    await learner.exposeFunction("fixturePageProof", (url: string) =>
      createHash("sha256").update(url + mockKey).digest("hex"));
    await learner.evaluate(() => {
      const client = window as unknown as {fixturePageProof: (url: string) => Promise<string>};
      const security = {
        configKey: "",
        async updateKeys(callback: () => void) {
          security.configKey = await client.fixturePageProof(location.href.split("#")[0]);
          callback();
        },
      };
      Object.assign(window, {SafeExamBrowser: {security}});
    });
    await learner.getByRole("button", {name: "Start exam", exact: true}).click();
    await expect(learner.getByText("Submit a report")).toBeVisible();
    await expect(learner.getByRole("button", {name: "Upload from phone"})).toHaveCount(0);
    await learner.getByLabel("Upload answer file").setInputFiles({
      name: "work.txt", mimeType: "text/plain", buffer: Buffer.from("report"),
    });
    await expect(learner.getByRole("button", {name: "work.txt"})).toBeVisible();
    await learner.getByRole("button", {name: "Finish and submit"}).first().click();
    const sent = learner.waitForResponse(r => /\/attempts\/[^/]+\/$/.test(r.url()) && r.request().method() === "POST");
    await learner.getByRole("button", {name: "Confirm submission"}).click();
    expect((await sent).status()).toBe(200);
  } finally { await learner.close(); }
});
