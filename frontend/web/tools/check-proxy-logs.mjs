import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { readFile } from "node:fs/promises";
import { test } from "node:test";

test("при отказе API прокси не пишет URL, cookie и исходную ошибку", { timeout: 30000 }, async (t) => {
  const routes = JSON.parse(await readFile(".next/routes-manifest.json", "utf8"));
  const route = routes.rewrites.afterFiles.find(r => r.source === "/api/feed/fresh");
  assert.equal(route?.destination, "http://127.0.0.1:1/api/feed/fresh",
    "Для проверки соберите Web с IMAGEBOARD_API_URL=http://127.0.0.1:1");
  const child = spawn(process.execPath, ["node_modules/next/dist/bin/next", "start", "-H", "127.0.0.1", "-p", "0"], {
    env: { ...process.env, IMAGEBOARD_API_URL: "http://127.0.0.1:1", NEXT_TELEMETRY_DISABLED: "1" },
    stdio: ["ignore", "pipe", "pipe"],
  });
  const closed = once(child, "close");
  t.after(async () => { child.kill(); await closed; });
  let logs = "";
  child.stderr.on("data", data => { logs += data; });
  const ready = new Promise((resolve, reject) => {
    child.once("exit", () => reject(new Error("Web завершился до запуска")));
    child.stdout.on("data", data => {
      logs += data;
      const url = logs.match(/http:\/\/127\.0\.0\.1:\d+/);
      if (url && logs.includes("Ready in")) resolve(url[0]);
    });
  });
  const origin = await ready;
  const response = await fetch(origin + "/api/feed/fresh?cursor=PrivateMarker", {
    headers: { Cookie: "session=PrivateMarker" }, signal: AbortSignal.timeout(10000),
  });
  assert.equal(response.status, 500);
  await response.text();
  child.kill();
  await closed;
  assert.doesNotMatch(logs, /PrivateMarker|ECONNREFUSED/);
  assert.equal(logs.split("WebProxyFailed").length - 1, 1);
});
