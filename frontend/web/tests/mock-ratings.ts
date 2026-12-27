import type { BrowserContext } from "@playwright/test";

export async function mockRatings({ context }: { context: BrowserContext }) {
  await context.route("**/api/votes/*/summary", route => {
    const ids: string[] = route.request().postDataJSON().ids;
    const items = ids.map(id => ({ id, score: 0, choice: 0 }));
    return route.fulfill({ json: { viewerId: null, items } });
  });
}
