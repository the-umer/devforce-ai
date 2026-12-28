import { expect, type Page, test } from "@playwright/test";

const SHOTS = process.env.SCREENSHOTS;
const shooter = (page: Page) => async (name: string) => { if (SHOTS) await page.screenshot({ path: `${SHOTS}/${name}.png`, fullPage: true }); };

// The second test looks at the project that the first one finished.
test.describe.configure({ mode: "serial" });

test("an owner describes an application, approves the plan, watches the work and downloads the result", async ({ page }) => {
  const problems: string[] = [];
  page.on("pageerror", (error) => problems.push(error.message));
  const shot = shooter(page);

  await page.goto("/");
  await expect(page).toHaveURL(/login/);
  await expect(page.getByRole("button", { name: "Create account" })).toBeEnabled();
  await page.getByLabel("Your name").fill("Owner");
  await page.getByLabel("Email").fill("owner@example.com");
  await page.getByLabel("Password").fill("correct horse battery");
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page.getByRole("heading", { name: "Overview" })).toBeVisible();
  await expect(page.getByText("Live updates on")).toBeVisible();
  await expect(page.getByText("No agent is working at the moment.")).toBeVisible();
  await shot("01-empty");

  await page.getByRole("link", { name: "New project" }).click();
  await page.getByLabel("Name", { exact: true }).fill("Notes");
  await page.getByLabel("Describe what you want").fill("Build a small service that stores notes. A title is required.");
  await shot("02-new-project");
  await page.getByRole("button", { name: "Start project" }).click();

  // Everything below changes without reloading the page.
  await expect(page.getByRole("heading", { name: "Approve the plan with 2 tasks" })).toBeVisible({ timeout: 60_000 });
  await page.getByText("Build the notes API").first().click();
  await shot("03-plan");
  await page.getByRole("button", { name: "Approve plan" }).click();

  const running = page.getByRole("region", { name: "Under review" }).or(page.getByRole("region", { name: "Testing" }));
  await expect(running.getByRole("link").first()).toBeVisible({ timeout: 120_000 });
  await shot("04-board");
  await page.goto("/");
  await expect(page.getByText("No agent is working at the moment.")).toBeHidden({ timeout: 60_000 });
  await shot("05-overview");
  await page.getByRole("link", { name: "Notes" }).first().click();

  await expect(page.getByRole("heading", { name: "Accept the finished project" })).toBeVisible({ timeout: 8 * 60_000 });
  await page.getByRole("button", { name: "Accept and merge" }).click();
  await expect(page.getByRole("heading", { name: "Accept the finished project" })).toBeHidden();
  await page.getByRole("tab", { name: "Report" }).click();
  await expect(page.getByText("The notes service is finished")).toBeVisible();
  await expect(page.getByText(/7 passed, 0 failed/)).toBeVisible();
  await shot("06-report");
  await page.getByRole("tab", { name: "Files" }).click();
  await page.getByRole("button", { name: "README.md" }).click();
  await expect(page.getByRole("heading", { name: "Limitations" })).toBeVisible();
  await shot("07-files");
  const download = page.waitForEvent("download");
  await page.getByRole("link", { name: "Download" }).click();
  expect((await download).suggestedFilename()).toBe("notes.zip");
  expect(problems).toEqual([]);
});

test("every section shows what happened", async ({ page }) => {
  const problems: string[] = [];
  page.on("pageerror", (error) => problems.push(error.message));
  const shot = shooter(page);
  await page.goto("/login");
  await page.getByLabel("Email").fill("owner@example.com");
  await page.getByLabel("Password").fill("correct horse battery");
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.getByRole("navigation").getByRole("link", { name: "Projects" }).click();
  await page.getByRole("link", { name: /Notes/ }).click();

  await page.getByRole("tab", { name: "Board" }).click();
  await page.getByRole("link", { name: /Build the notes API/ }).click();
  await expect(page.getByText("A missing note gives 500", { exact: true })).toBeVisible();
  await shot("08-task");

  const sections: [string, RegExp][] = [
    ["Agents", /Working on|Not working/], ["Tasks", /Build the notes API/], ["Activity logs", /Tool denied|Task completed/],
    ["Agent communication", /to/], ["Code reviews", /The list has no limit/], ["Testing reports", /Final validation/],
    ["Project memory", /No sign-in/], ["Settings", /Demonstration mode is on/],
  ];
  for (const [section, content] of sections) {
    await page.getByRole("navigation").getByRole("link", { name: section }).click();
    await expect(page.getByRole("heading", { level: 1, name: section })).toBeVisible();
    await expect(page.getByText(content).first()).toBeVisible();
    await shot(`09-${section.toLowerCase().replaceAll(" ", "-")}`);
  }
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/projects");
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await shot("10-phone");
  expect(problems).toEqual([]);
});
