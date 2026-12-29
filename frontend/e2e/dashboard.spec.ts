import { expect, type Page, test } from "@playwright/test";

const shots = process.env.AETHER6_SCREENSHOTS;
const shoot = async (page: Page, name: string) => {
  if (shots) await page.screenshot({ path: `${shots}/${name}.png`, fullPage: true });
};
const open = (page: Page, name: string) =>
  page.getByRole("navigation").getByRole("link", { name, exact: true }).click();

let problems: string[];
test.beforeEach(({ page }) => {
  problems = [];
  page.on("pageerror", (e) => problems.push(e.message));
  page.on("console", (m) => m.type() === "error" && problems.push(`${m.text()} ${m.location().url}`));
});
test.afterEach(() => expect(problems).toEqual([]));

test("build a scenario, run it, fail a station and see the effect", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByText("Start the simulation to see data.").first()).toBeVisible();

  await open(page, "Scenarios");
  await page.getByRole("button", { name: /^default/ }).click();
  await page.getByLabel(/^Name/).fill("e2e_run");
  await page.getByLabel("Duration (s)", { exact: true }).fill("3000");
  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect(page.getByRole("status")).toHaveText("Saved “e2e_run”.");
  await shoot(page, "scenarios");
  await page.getByRole("button", { name: "Run scenario" }).click();

  await expect(page.getByRole("heading", { name: "Overview" })).toBeVisible();
  await page.getByLabel("Speed").selectOption("50");
  await expect(page.getByText("7 of 7")).toBeVisible();
  await expect(page.getByTestId("clock")).toHaveText(/^0[1-9]:/, { timeout: 15_000 });

  await open(page, "Live network");
  await page.getByRole("button", { name: /^BS-003, / }).click();
  await expect(page.getByRole("region", { name: "BS-003", exact: true })).toContainText("Healthy");
  await page.getByLabel("Ends after").fill("1500");
  await page.getByRole("button", { name: "Inject now" }).click();
  await expect(page.getByRole("button", { name: /^BS-003, Failed/ })).toBeVisible();
  await expect(page.getByRole("button", { name: "Put to sleep" })).toBeDisabled();
  await shoot(page, "network-dark");

  await page.getByRole("button", { name: /^BS-005, / }).press("Enter");
  await page.getByRole("button", { name: "Put to sleep" }).click();
  await expect(page.getByRole("button", { name: /^BS-005, Asleep/ })).toBeVisible();

  await open(page, "Overview");
  await expect(page.getByText("5 of 7")).toBeVisible();
  await expect(page.getByText("1 asleep, 1 failed")).toBeVisible();
  await expect(page.getByRole("region", { name: "Active events" })).toContainText(
    "Station failure started",
  );
  await expect(page.getByRole("img", { name: "Traffic over simulated time" })).toBeVisible();
  await shoot(page, "overview-dark");
  await page.getByRole("button", { name: "Light mode" }).click();
  await shoot(page, "overview-light");
  await open(page, "Live network");
  await page.waitForTimeout(500);
  await shoot(page, "network-light");
  await open(page, "Energy");
  await shoot(page, "energy-light");

  await page.getByRole("button", { name: "Stop" }).click();
  await open(page, "Logs and runs");
  await expect(page.getByRole("region", { name: "Events of this run" })).toContainText(
    "Station asleep",
  );
  const run = page.getByRole("row", { name: /e2e_run/ }).first();
  await expect(run).toContainText("steered by hand");
  await expect(run).toContainText("stopped");
  await shoot(page, "logs-light");
});

test("the reactive controller repairs a cut backhaul and explains why", async ({ page }) => {
  await page.goto("/#/scenarios");
  await page.getByRole("button", { name: /^backhaul failure/ }).click();
  await page.getByLabel("Controller").selectOption({ label: "Reactive self-healing" });
  await page.getByRole("button", { name: "Run scenario" }).click();
  await page.getByLabel("Speed").selectOption("0");
  await open(page, "Self-healing");
  const actions = page.getByRole("region", { name: "Controller actions" });
  await expect(actions).toContainText("Return to its own backhaul", { timeout: 20_000 });
  await expect(actions).toContainText("carry traffic over a neighbour");
  await expect(page.getByRole("region", { name: "Incidents" })).toContainText("Backhaul fault");
  await shoot(page, "healing");
  await open(page, "Predictions");
  // Which of the two depends on whether models have been trained on this computer
  await expect(page.getByRole("region", { name: /^(Live|No models)/ })).toContainText(
    /Predicted at|make models/,
    { timeout: 20_000 },
  );
  await shoot(page, "predictions");
});

test("a person approves and undoes what the unified controller proposes", async ({ page }) => {
  await page.goto("/#/scenarios");
  await page.getByRole("button", { name: /^backhaul failure/ }).click();
  await page.getByLabel("Controller").selectOption("unified");
  await page.getByLabel("Speed").selectOption("1"); // time to switch to manual
  await page.getByRole("button", { name: "Run scenario" }).click();
  await open(page, "Self-healing");
  await page.getByLabel("Act without asking").uncheck();
  await page.getByLabel("Speed").selectOption("50");
  const decisions = page.getByRole("region", { name: "Decisions" });
  await expect(decisions).toContainText("Waiting for approval", { timeout: 40_000 });
  await page.getByRole("button", { name: "Pause" }).click();
  await expect(page.getByRole("button", { name: /^(Resume|Continue)/ })).toBeVisible();
  await decisions.getByText(/options compared/).first().click();
  await decisions.getByRole("button", { name: "Approve" }).click();
  await expect(decisions).toContainText("Executed");
  await expect(page.getByRole("region", { name: "Controller actions" })).toContainText("Send traffic through");
  await shoot(page, "decisions");
  await decisions.getByRole("button", { name: "Undo" }).click();
  await expect(decisions).toContainText("Rolled back");
  await page.getByLabel("Act without asking").check();
  await open(page, "Digital twin");
  await page.getByRole("region", { name: "If a station failed" }).getByRole("button").click();
  await expect(page.getByRole("region", { name: "If a station failed" })).toContainText("BS-007");
});

test("the twin compares options without carrying them out", async ({ page }) => {
  await page.goto("/#/twin");
  await expect(page.getByText("In step")).toBeVisible(); // from the run of the previous test
  const form = page.getByRole("region", { name: "What if" });
  await form.getByRole("button", { name: "Add option" }).click();
  await form.getByLabel("Action").nth(1).selectOption({ label: "Set handover bias (dB)" });
  await form.getByLabel("Look ahead").selectOption("10");
  await form.getByRole("button", { name: "Evaluate" }).click();
  const result = page.getByRole("region", { name: "Predicted outcomes" });
  await expect(result).toContainText("No action", { timeout: 20_000 });
  await expect(result).toContainText("BS-001: Put to sleep");
  await expect(result).toContainText("BS-001: Set handover bias to -4 dB");
  await shoot(page, "twin");
  await open(page, "Logs and runs");
  await expect(page.getByRole("region", { name: "Events of this run" })).not.toContainText("asleep");
});

test("the Aether6 controller saves energy and shows what else could be saved", async ({ page }) => {
  await page.goto("/#/scenarios");
  await page.getByRole("button", { name: /^quiet night/ }).click();
  await page.getByLabel("Controller").selectOption("aether6");
  await page.getByRole("button", { name: "Run scenario" }).click();
  await page.getByLabel("Speed").selectOption("50");
  await open(page, "Self-healing");
  const decisions = page.getByRole("region", { name: "Decisions" });
  await expect(decisions).toContainText("Put to sleep", { timeout: 40_000 });
  await expect(decisions).toContainText("without breaking a constraint");
  await open(page, "Energy");
  const savings = page.getByRole("region", { name: "What could be saved now" });
  await savings.getByRole("button").click();
  await expect(savings).toContainText("Predicted from the state at", { timeout: 20_000 });
  await shoot(page, "energy");
  await page.getByRole("button", { name: "Stop" }).click();
});

test("an invalid scenario is explained and does not replace the simulation", async ({ page }) => {
  await page.goto("/#/scenarios");
  await page.getByRole("region", { name: "General" }).getByLabel("Duration (s)").fill("-5");
  await page.getByRole("button", { name: "Run scenario" }).click();
  await expect(page.getByRole("alert")).toContainText("duration_s");
  problems = problems.filter((p) => !p.includes("422")); // Chrome logs the expected refusal
});

test("scenario files are checked on import", async ({ page }) => {
  await page.goto("/#/scenarios");
  const file = page.getByLabel("Import scenario file");
  const upload = (text: string) =>
    file.setInputFiles({ name: "s.json", mimeType: "application/json", buffer: Buffer.from(text) });
  await upload("{oops");
  await expect(page.getByRole("alert")).toContainText("s.json is not a valid JSON file.");
  await upload('{"name": "imported", "seed": 7}');
  await expect(page.getByLabel(/^Name/)).toHaveValue("imported");
  await expect(page.getByLabel("Random seed")).toHaveValue("7");
});

test("the layout fits a phone", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const pages = ["network", "healing", "predictions", "twin", "energy", "scenarios", "experiments", "logs"];
  for (const path of ["/", ...pages.map((p) => `/#/${p}`)]) {
    await page.goto(path);
    await expect(page.locator("h1")).toBeVisible();
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    );
    expect(overflow, path).toBeLessThanOrEqual(0);
  }
});

test("plan an experiment, watch it finish, compare the controllers and export", async ({ page }) => {
  await page.goto("/#/experiments");
  await page.getByLabel(/^Name/).fill("e2e_experiment");
  await page.getByRole("checkbox", { name: "backhaul failure" }).check();
  await page.getByRole("checkbox", { name: "B: fixed rules" }).check();
  await page.getByRole("checkbox", { name: "Aether6", exact: true }).uncheck();
  await expect(page.getByRole("button", { name: "Start runs" })).toBeDisabled();
  await page.getByLabel("Compare the others with").selectOption({ label: "B: fixed rules" });
  await page.getByLabel("Seeds", { exact: true }).fill("2");
  await page.getByLabel("Duration (s)").fill("150");
  await page.getByRole("button", { name: "Start 4 runs" }).click();
  const list = page.getByRole("region", { name: "Experiments", exact: true });
  await expect(list).toContainText("Finished, 4 of 4 runs", { timeout: 30_000 });

  const results = page.getByRole("region", { name: "backhaul failure" });
  await expect(results).toContainText("2 of 2 seeds complete");
  await expect(results).toContainText("vs A: no control");
  await page.getByLabel("Metric").selectOption({ label: "Mean power, W" });
  await expect(results).toContainText("Mean power, W");
  await shoot(page, "experiments");
  await page.setViewportSize({ width: 390, height: 844 });
  const overflow = () =>
    page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  expect(await overflow()).toBeLessThanOrEqual(0);
  await page.setViewportSize({ width: 1440, height: 900 });
  const download = page.waitForEvent("download");
  await page.getByRole("link", { name: "Export as ZIP" }).click();
  expect((await download).suggestedFilename()).toBe("aether6-experiment-1.zip");

  page.once("dialog", (dialog) => dialog.accept());
  await list.getByRole("button", { name: /^Delete e2e_experiment/ }).click();
  await expect(list).toContainText("No experiments yet.");
});
