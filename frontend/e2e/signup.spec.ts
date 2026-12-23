import { readdir, readFile } from "node:fs/promises";
import { join } from "node:path";
import { expect, test } from "@playwright/test";
import { csrfHeaders, login } from "./exam-helpers";

const base = process.env.E2E_SUBPATH || "";

test("only approved domains can activate a new learner on the sign-in page", async ({page,browser}) => {
  test.skip(!process.env.TEST_EMAIL_DIR, "Requires the test-only file mail backend.");
  test.setTimeout(120_000);
  await login(page);
  const url = base + "/api/settings/";
  const original = (await (await page.request.get(url)).json()).registration;
  test.skip(!original.available, "Managed sign-in has no local activation.");
  const learner = await browser.newPage({baseURL:new URL(page.url()).origin, viewport:{width:375,height:800}});
  try {
    await page.goto(base + "/settings");
    const domains = page.getByLabel("Allowed email domains");
    await domains.fill("example.com");
    await page.getByRole("button",{name:"Save registration settings"}).click();
    await expect(page.getByText("Registration settings saved.")).toBeVisible();
    await learner.goto(base + "/");
    await learner.getByRole("button",{name:"Create a learner account"}).click();
    const address = "activate-" + Date.now() + "@example.com";
    await learner.getByLabel("Email",{exact:true}).fill(address);
    await learner.getByRole("button",{name:"Send activation code"}).click();
    await learner.getByLabel("Display name").fill("New participant");
    let code = "";
    await expect.poll(async () => {
      for (const file of await readdir(process.env.TEST_EMAIL_DIR!)) {
        const text = await readFile(join(process.env.TEST_EMAIL_DIR!,file),"utf8");
        if (text.includes("To: " + address)) code = text.match(/^\d{6}\r?$/m)?.[0].trim() || "";
      }
      return code.length;
    }).toBe(6);
    await learner.getByLabel("Six-digit verification code").fill(code);
    expect(await learner.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    await learner.getByRole("button",{name:"Activate account"}).click();
    await expect(learner.locator("header.topbar")).toBeVisible({timeout:20000});
    const session = await (await learner.request.get(base + "/api/auth/session/")).json();
    expect(session.user.role).toBe("learner");
    expect(session.user.employment).toBe("contractor");
    expect((await learner.request.get(url)).status()).toBe(403);
  } finally {
    const response = await page.request.put(url+"registration/",{
      headers: await csrfHeaders(page), data: {domains:original.domains},
    });
    await learner.close();
    expect(response.ok()).toBe(true);
  }
});
