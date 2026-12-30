// T-509: the landing page starts a project from what the visitor typed; public pages fit a phone.
import { expect, test } from "@playwright/test";

import { expectNoHorizontalScroll } from "./layout";
import { installMock } from "./mock";
import { fakeSession, signIn } from "./session";

const mock = process.env.E2E_MOCK === "1";

test.describe("landing", () => {
  test.skip(!mock, "only with the API answered by the test");

  test("the text from the landing form becomes the new project", async ({ page }) => {
    await installMock(page);
    await signIn(page, "http://sb.test", fakeSession());
    await page.goto("/");
    await expect(page.getByRole("heading", { level: 1 })).toContainText("Техническое задание");
    await expect(page.getByRole("button", { name: "Начать" })).toBeDisabled();
    await page.getByRole("button", { name: "автосервис" }).click();
    await page.getByRole("button", { name: "Начать" }).click();
    await expect(page).toHaveURL(/\/projects$/);
    const dialog = page.getByRole("dialog", { name: "Новый проект" });
    await expect(dialog.getByLabel("Чем вы занимаетесь?")).toHaveValue(/Автосервис, 4 мастера/);
    await dialog.getByRole("button", { name: "Создать проект" }).click();
    await expect(page.getByRole("heading", { name: "Автосервис" })).toBeVisible();
  });

  test("the example ТЗ opens and closes with Escape", async ({ page }) => {
    await page.goto("/");
    await page.getByRole("button", { name: "Посмотреть пример готового ТЗ" }).click();
    const dialog = page.getByRole("dialog", { name: "Пример готового ТЗ" });
    await expect(dialog).toContainText("из ответа");
    await page.keyboard.press("Escape");
    await expect(dialog).toBeHidden();
  });

  test("the results page shows the final S6 matrix and the hypotheses of the plan", async ({ page }) => {
    await page.goto("/eval");
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Результаты эксперимента");
    await expect(page.getByRole("note")).toHaveCount(0); // the dev warning is gone with the final matrix (T-602)
    for (const h of ["H1a", "H1b", "H2a", "H2b", "H3"]) await expect(page.getByRole("heading", { name: h, exact: true })).toBeVisible();
    await expect(page.getByText("dev — не вывод")).toHaveCount(0);
    await expect(page.getByText("подтверждена", { exact: true })).toHaveCount(2);
    await expect(page.getByText("не обнаружено", { exact: true })).toHaveCount(3);
  });

  for (const path of ["/", "/login", "/eval"]) {
    test(`${path} has no horizontal scroll at 320 px`, async ({ page }) => {
      await page.setViewportSize({ width: 320, height: 640 });
      await page.goto(path);
      await expectNoHorizontalScroll(page, path);
    });
  }
});
