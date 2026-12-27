// Проверка автономного прототипа тем же Chromium, что и у веб-клиента.
const assert = require("node:assert/strict");
const path = require("node:path");
const { pathToFileURL } = require("node:url");
const { createRequire } = require("node:module");
const web = createRequire(path.resolve(__dirname, "../../../frontend/web/package.json"));
const { chromium, devices } = web("@playwright/test");

const root = pathToFileURL(__dirname + path.sep);
const variants = ["read", "club", "compact"];
const screens = ["feed", "post", "profile", "community"];
const sizes = { mobile: [412, 839], desktop: [1280, 720] };
const reference = new Map();

async function checkGallery(page) {
  await page.goto(new URL("index.html", root).href);
  for (const [size, [width, height]] of Object.entries(sizes)) {
    await page.locator(`[data-size="${size}"]`).click();
    for (const screen of screens) {
      await page.locator(`[data-screen="${screen}"]`).click();
      await noOverflow(page);
      assert.equal(await page.locator("iframe").count(), 3);
      for (const variant of variants) {
        const view = page.frameLocator(`iframe[data-variant="${variant}"]`);
        await view.locator(`body.${variant} main[data-page="${screen}"]`).waitFor();
        const viewport = await view.locator("body").evaluate(() => [innerWidth, innerHeight]);
        assert.deepEqual(viewport, [width, height]);
      }
    }
  }
}

async function checkErrorGallery(page) {
  await page.goto(new URL("index.html", root).href);
  await page.locator('[data-screen="error"]').click();
  for (const variant of variants) {
    await page.locator(`[data-view="${variant}"]`).click();
    const view = page.frameLocator(`iframe[data-variant="${variant}"]`);
    const visible = await view.locator("#problem").evaluate(p => {
      const box = p.getBoundingClientRect();
      return box.top >= 0 && box.bottom <= innerHeight && !p.hidden;
    });
    assert.ok(visible, variant);
    await view.locator("#comment").fill("Проверяю исправление");
    await page.locator('[data-size="mobile"]').click();
    assert.equal(await view.locator("#comment").inputValue(), "Проверяю исправление");
    await view.locator("#send").click();
    await view.locator("#comment-4:focus").waitFor();
    assert.equal(await view.getByRole("alert").count(), 0);
  }
}

async function checkLayout(page, variant, size) {
  for (const screen of screens) {
    await page.goto(new URL(`screen.html?v=${variant}#${screen}`, root).href);
    await page.locator(`main[data-page="${screen}"]`).waitFor();
    assert.equal(await page.locator("header nav").count(), 1);
    assert.equal(await page.locator("h1").count(), 1);
    const copy = (await page.locator("main [data-copy]").allTextContents()).sort();
    assert.ok(copy.length, screen);
    if (!reference.has(screen)) reference.set(screen, copy);
    assert.deepEqual(copy, reference.get(screen));
    if (screen === "feed") {
      assert.equal(await page.locator("#entry-1 .community").count(), 0);
      assert.ok(await page.locator("#entry-0 .author").evaluate(a => a.textContent.length > 30));
    }
    await noOverflow(page);
    if (process.argv.includes("--screenshots")) {
      await page.screenshot({ path: `artifacts/dvp-88/${variant}-${screen}-${size}.png`, fullPage: true, scale: "css" });
    }
    await page.setViewportSize({ width: 320, height: 640 });
    await page.evaluate(() => document.documentElement.style.fontSize = "150%");
    await noOverflow(page);
    await page.evaluate(() => document.documentElement.style.fontSize = "");
    const [width, height] = sizes[size];
    await page.setViewportSize({ width, height });
  }
}

async function noOverflow(page) {
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), page.url());
}

async function checkActions(page, variant, size) {
  const navigate = screen => page.goto(new URL(`screen.html?v=${variant}#${screen}`, root).href);
  const enter = selector => page.locator(selector).press("Enter");
  const focused = selector => page.locator(selector + ":focus").waitFor();
  await navigate("feed");
  await enter("#open-0");
  await page.locator("main[data-page=post]").waitFor();
  assert.equal(await page.locator("#comments article").count(), 4);
  await focused(".back");
  await enter("#reply-0");
  await page.fill("#comment", "Черновик");
  await enter("#cancel");
  assert.equal(await page.inputValue("#comment"), "Черновик");
  await page.getByRole("status").filter({ hasText: "под постом" }).waitFor();
  await page.fill("#comment", "");
  await enter("#reply-1");
  await focused("#comment");
  assert.match(await page.locator('label[for="comment"]').innerText(), /Константинова/);
  await enter("#send");
  await focused("#comment");
  assert.match(await page.getByRole("alert").innerText(), /текст/i);
  assert.equal(await page.locator("#comment").getAttribute("aria-invalid"), "true");
  if (process.argv.includes("--screenshots")) {
    await page.screenshot({ path: `artifacts/dvp-88/${variant}-error-${size}.png`, scale: "css" });
  }
  await page.fill("#comment", "<b>Отвечаю</b>");
  await enter("#send");
  await focused("#comment-4");
  assert.equal(await page.getByText("<b>Отвечаю</b>", { exact: true }).count(), 1);
  await enter("#comment-4 .parent");
  await focused("#comment-1");
  await enter(".back");
  await focused("#open-0");
  await enter("#open-1");
  await page.getByRole("heading", { name: "Пост без сообщества" }).waitFor();
  await page.goBack();
  await focused("#open-1");
  await enter("#entry-0 .author");
  await page.locator("main[data-page=profile]").waitFor();
  await enter("#open-3");
  await page.locator("main[data-page=post]").waitFor();
  await enter(".back");
  await focused("#open-3");
  await enter("#entry-0 .community");
  await enter("#membership");
  await page.getByRole("button", { name: "Вступить в сообщество" }).waitFor();
  await enter("#membership");
  await enter(".actions .primary");
  assert.equal(await page.locator("select").inputValue(), "0");
  await page.fill("#text", "Пробная запись");
  await enter("#publish");
  await page.getByText("Пробная запись", { exact: true }).waitFor();
  await enter("#fresh");
  await page.locator("main[data-page=feed]").waitFor();
  assert.equal(await page.locator(".preview [data-copy]").first().innerText(), "Пробная запись");
  await noOverflow(page);
}

async function verify() {
  const browser = await chromium.launch();
  const errors = [];
  try {
    console.log("Chromium", browser.version());
    for (const [size, [width, height]] of Object.entries(sizes)) {
      const page = await browser.newPage({
        ...(size === "mobile" ? devices["Pixel 7"] : devices["Desktop Chrome"]),
        viewport: { width, height }, locale: "ru-RU"
      });
      page.setDefaultTimeout(4000);
      page.on("pageerror", error => errors.push(error.message));
      page.on("request", request => {
        if (request.url().startsWith("http")) errors.push(request.url());
      });
      if (size === "desktop") await checkGallery(page);
      else await checkErrorGallery(page);
      for (const variant of variants) {
        await checkLayout(page, variant, size);
        await checkActions(page, variant, size);
        console.log(size, variant, screens.join(", "));
      }
      await page.close();
    }
    assert.deepEqual(errors, []);
  } finally {
    await browser.close();
  }
}

verify().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
