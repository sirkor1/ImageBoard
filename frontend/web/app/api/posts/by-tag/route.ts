import { forwardPrivateRequest } from "../../tag-request";

export function GET(request: Request) {
  return forwardPrivateRequest(request, "/api/posts/by-tag" + new URL(request.url).search);
}
