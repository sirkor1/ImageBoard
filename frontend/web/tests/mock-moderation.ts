import type { BrowserContext } from "@playwright/test";

export async function mockReaderAccess({ context }: { context: BrowserContext }) {
  await context.route("**/api/moderation/access", route => route.fulfill({ json: { canModerate: false } }));
}
