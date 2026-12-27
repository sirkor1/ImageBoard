import { expect, test } from "@playwright/test";

test("каталог без API, клавиатура и повтор без потери текста", async ({ page }) => {
  const calls: string[] = [];
  page.on("request", r => { if (r.url().includes("/api/")) calls.push(r.url()); });
  await page.goto("/");
  await expect(page).toHaveURL("/");
  const field = page.getByLabel("Твой ответ");
  await expect(field).toHaveAccessibleDescription(/Введи текст/);
  await field.fill("Около моста");
  await page.keyboard.press("Tab");
  const save = page.getByRole("button", { name: "Отправить ответ" });
  await expect(save).toBeFocused();
  await expect(save).toHaveCSS("outline-width", "3px");
  await save.press("Enter");
  await expect(page.getByRole("button", { name: "Отправляем…" })).toBeDisabled();
  await page.getByRole("button", { name: "Завершить с ошибкой" }).click();
  await expect(page.getByRole("main").getByRole("alert")).toContainText("Не удалось");
  await expect(field).toHaveValue("Около моста");
  await save.click();
  await page.getByRole("button", { name: "Завершить успешно" }).click();
  await expect(page.getByText("Ответ добавлен.")).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  expect(calls).toEqual([]);
});
