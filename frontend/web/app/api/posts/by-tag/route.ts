import { forwardTagRequest } from "../../tag-request";

export function GET(request: Request) {
  return forwardTagRequest(request, "/api/posts/by-tag" + new URL(request.url).search);
}
