import { forwardPrivateRequest } from "../../../tag-request";

async function setIgnored(request: Request, { params }: { params: Promise<{ key: string }> }) {
  const { key } = await params;
  return forwardPrivateRequest(request, "/api/me/ignored-tags/" + encodeURIComponent(key));
}

export { setIgnored as PUT, setIgnored as DELETE };
