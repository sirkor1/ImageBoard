import { forwardPrivateRequest } from "../tag-request";

function forward(request: Request) {
  return forwardPrivateRequest(request, "/api/reading-history" + new URL(request.url).search);
}

export { forward as GET, forward as POST };
