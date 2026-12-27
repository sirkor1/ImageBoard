import { expect, test } from "@playwright/test";
import { renderToStaticMarkup } from "react-dom/server";
import { ActionLink, Button, Field, Message } from "../components/ui/controls";

test("действия и поля сохраняют семантику HTML и связь с ошибкой", async ({ page }) => {
  await page.setContent(renderToStaticMarkup(
    <form>
      <Field id="name" label="Имя" hint="До 64 символов" error="Уже занято" defaultValue="Атлас" />
      <Field as="textarea" id="bio" label="О себе" />
      <Field as="select" id="choice" label="Где"><option>Здесь</option></Field>
      <Button pending>Сохраняем…</Button>
      <Button variant="secondary">Отменить</Button>
      <ActionLink href="/feed/fresh">К ленте</ActionLink>
      <Message kind="error">Попробуй ещё раз.</Message>
    </form>
  ));
  const input = page.getByLabel("Имя");
  await expect(input).toHaveAccessibleDescription("До 64 символов Уже занято");
  await expect(input).toHaveAttribute("aria-invalid", "true");
  await expect(input).toHaveValue("Атлас");
  await expect(page.getByLabel("О себе")).toBeEditable();
  await expect(page.getByRole("combobox", { name: "Где" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Сохраняем…" })).toBeDisabled();
  await expect(page.getByRole("button", { name: "Отменить" })).toHaveAttribute("type", "button");
  await expect(page.getByRole("link")).toHaveAttribute("href", "/feed/fresh");
  await expect(page.getByRole("alert")).toHaveText("Попробуй ещё раз.");
});
