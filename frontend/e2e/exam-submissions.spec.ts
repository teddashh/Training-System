import { expect, test } from "@playwright/test";
import { login, post, startInPlayer } from "./exam-helpers";

const path = (route: string) => (process.env.E2E_SUBPATH || "") + route;
const textFile = (name: string) => ({ name, mimeType: "text/plain", buffer: Buffer.from("Independent work") });

test("teacher attachment, hidden fixture, file-only submission from a second device and scoped review", async ({page, browser}) => {
  test.setTimeout(100000);
  await login(page);
  const username = "files-" + Date.now(), email = username + "@example.test", password = crypto.randomUUID() + "Aa4!";
  await post(page, "users/", {username, email, password, display_name: "File learner", role: "learner"});
  const title = "Written assignment " + Date.now();
  const exam = await post<{id: number}>(page, "exams/", {
    title, published: true, style: "standard", duration_minutes: 10, allow_skip: false,
    questions: [{description: "Submit a report", type: "essay", points: 10, options: [], solution: []}],
  });
  await page.goto(path("/exams?view=library"));
  await page.getByRole("button", {name: "Edit " + title, exact: true}).click();
  const editor = page.getByRole("dialog", {name: "Edit exam", exact: true});
  const input = editor.getByLabel("Upload question attachment", {exact: true});
  await expect(input).toBeVisible();
  await input.setInputFiles(textFile("instructions.txt"));
  await expect(editor.getByRole("button", {name: "instructions.txt"})).toBeVisible();
  await editor.getByLabel("Hide the next upload from learners").check();
  await input.setInputFiles(textFile("fixture.txt"));
  await expect(editor.getByRole("button", {name: "fixture.txt"})).toBeVisible();
  await editor.getByLabel("Accept a file as an answer").check();
  await editor.getByRole("button", {name: "Save exam", exact: true}).click();
  await expect(editor).toHaveCount(0);
  const baseURL = new URL(page.url()).origin;
  const learner = await browser.newPage({baseURL});
  const phone = await browser.newPage({baseURL, viewport: {width: 360, height: 740}});
  try {
    await login(learner, email, password);
    await startInPlayer(learner, exam.id);
    await expect(learner.getByText("fixture.txt")).toHaveCount(0);
    const handout = learner.waitForEvent("download");
    await learner.getByRole("button", {name: "instructions.txt"}).click();
    expect((await handout).suggestedFilename()).toBe("instructions.txt");
    await learner.getByLabel("Upload answer file").setInputFiles(textFile("local.txt"));
    await expect(learner.getByRole("button", {name: "local.txt"})).toBeVisible();
    await learner.getByRole("button", {name: "Upload from phone"}).click();
    await expect(learner.getByRole("img", {name: "Single-use upload code"})).toBeVisible();
    const link = await learner.getByRole("link", {name: "Open phone upload"}).getAttribute("href");
    await phone.goto(link!);
    await phone.getByLabel("Upload answer file").setInputFiles(textFile("phone.txt"));
    await phone.getByRole("button", {name: "Send file"}).click();
    await expect(phone.getByRole("status")).toHaveText("File received. Return to the exam.");
    expect(await phone.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBeTruthy();
    await expect(learner.getByRole("button", {name: "phone.txt"})).toBeVisible({timeout: 12000});
    await learner.getByRole("button", {name: "Finish and submit"}).first().click();
    const submit = learner.waitForResponse(r => /\/attempts\/[^/]+\/$/.test(r.url()) && r.request().method() === "POST");
    await learner.getByRole("button", {name: "Confirm submission"}).click();
    expect((await submit).status()).toBe(200);
    await page.goto(path("/results"));
    await page.getByLabel("Filter by exam").selectOption(String(exam.id));
    const exported = page.waitForEvent("download");
    await page.getByRole("button", {name: "Download submissions ZIP"}).click();
    expect((await exported).suggestedFilename()).toMatch(/submissions\.zip$/);
    await page.getByRole("row").filter({hasText: title}).getByRole("button", {name: "Grade attempt"}).click();
    const downloaded = page.waitForEvent("download");
    await page.getByRole("dialog").getByRole("button", {name: "phone.txt"}).click();
    expect((await downloaded).suggestedFilename()).toBe("phone.txt");
  } finally {
    await learner.close();
    await phone.close();
  }
});
