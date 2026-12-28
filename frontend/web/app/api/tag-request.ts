// При сетевом сбое стандартный proxy Next пишет полный URL с тегом и курсором.
// Используем только адрес API из конфигурации и заранее известные маршруты.
export async function forwardPrivateRequest(request: Request, path: string) {
  const origin = new URL(process.env.IMAGEBOARD_API_URL ?? "http://localhost:5208").origin;
  const outgoing = new Headers({ "Cache-Control": "private, no-store" });
  if (request.headers.get("x-expected-user-id") === "")
    return new Response(null, { status: 400, headers: outgoing });

  const headers = new Headers();
  for (const name of ["cookie", "x-expected-user-id", "traceparent"]) {
    const value = request.headers.get(name);
    if (value !== null) headers.set(name, value);
  }

  const post = request.method === "POST";
  if (post) headers.set("Content-Type", request.headers.get("content-type") ?? "");
  try {
    const response = await fetch(origin + path, {
      body: post ? await request.arrayBuffer() : undefined,
      method: request.method, headers, signal: request.signal, redirect: "error", cache: "no-store",
    });
    const type = response.headers.get("content-type");
    if (type) outgoing.set("Content-Type", type);
    return new Response(response.body, { status: response.status, headers: outgoing });
  } catch {
    return new Response(null, { status: 502, headers: outgoing });
  }
}
