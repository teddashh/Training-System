import { readFile } from "node:fs/promises";
import { expect, test } from "@playwright/test";
import { login, post } from "./exam-helpers";

test("bank files round-trip the selected row only after preview and confirmation", async ({ page }) => {
  test.setTimeout(90_000);
  const failures: string[] = [];
  page.on("pageerror", error => failures.push(error.message));
  await login(page);
  const title = "Channels " + Date.now();
  await post(page, "question-bank/", {
    description: title, type: "single", options: ["Public", "Service desk"], solution: [1], points: 4,
    topic: "Incidents", tags: ["reporting"],
  });
  await page.goto((process.env.E2E_SUBPATH || "") + "/question-bank");
  const rows = page.locator(".question-bank-table tbody tr").filter({ hasText: title });
  await expect(rows).toHaveCount(1);
  await page.getByRole("button", { name: "Import or export questions" }).click();
  const dialog = page.getByRole("dialog");
  const download = async (name: string) => {
    const [file] = await Promise.all([page.waitForEvent("download"), dialog.getByRole("button", { name }).click()]);
    return { name: file.suggestedFilename(), buffer: await readFile(await file.path()) };
  };
  await dialog.getByLabel("File type").selectOption("yaml");
  await dialog.getByLabel("Question format").selectOption("yaksh");
  const template = await download("Download template");
  expect(template.name).toBe("yaksh-template.yaml");
  await dialog.getByRole("button", { name: "Export questions" }).click();
  await dialog.getByLabel("File type").selectOption("zip");
  await dialog.getByLabel("Question format").selectOption("bank");
  await dialog.getByRole("checkbox", { name: new RegExp(title) }).check();
  const zip = await download("Export selection");
  expect(zip.name).toBe("bank-export.zip");
  await page.setViewportSize({width: 390, height: 844});
  await dialog.getByRole("button", { name: "Import questions" }).click();
  const input = dialog.locator("input[type=file]");
  await input.setInputFiles({ ...template, mimeType: "application/yaml" });
  await dialog.getByRole("button", { name: "Preview import" }).click();
  await expect(dialog.getByText("Where do you open a support ticket?")).toBeVisible();
  const apply = dialog.getByRole("button", { name: "Confirm import" });
  await input.setInputFiles({ ...zip, mimeType: "application/zip" });
  await expect(apply).toBeHidden();
  await dialog.getByRole("button", { name: "Preview import" }).click();
  await expect(dialog.getByText(title, {exact: true})).toBeVisible();
  await expect(dialog.getByText("Service desk", {exact: true})).toBeVisible();
  await expect(rows).toHaveCount(1);
  expect(await dialog.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
  await apply.click();
  await expect(dialog).toBeHidden();
  await expect(rows).toHaveCount(2);
  await page.reload();
  await expect(rows).toHaveCount(2);
  expect(failures).toEqual([]);
});
