import type { NextConfig } from "next";

const apiOrigin = new URL(process.env.IMAGEBOARD_API_URL ?? "http://localhost:5208").origin;

const config: NextConfig = {
  agentRules: false,
  logging: { incomingRequests: { ignore: [/^\/(?:api\/(?:me\/ignored-tags|posts\/by-tag)|tags\/)/] } },
  experimental: { agentUpgrade: false },
  async rewrites() {
    return [
      { source: "/api/moderation/access", destination: `${apiOrigin}/api/moderation/access` },
      { source: "/api/moderation/reports", destination: `${apiOrigin}/api/moderation/reports` },
      { source: "/api/moderation/reports/:id/decision", destination: `${apiOrigin}/api/moderation/reports/:id/decision` },
      { source: "/api/votes/:kind/:target", destination: `${apiOrigin}/api/votes/:kind/:target` },
      { source: "/api/feed/fresh", destination: `${apiOrigin}/api/feed/fresh` },
      { source: "/api/feed/hot", destination: `${apiOrigin}/api/feed/hot` },
      { source: "/api/identity/accounts", destination: `${apiOrigin}/api/identity/accounts` },
      { source: "/api/identity/session", destination: `${apiOrigin}/api/identity/session` },
      { source: "/api/users/:userId/profile", destination: `${apiOrigin}/api/users/:userId/profile` },
      { source: "/api/me/ignored-tags", destination: `${apiOrigin}/api/me/ignored-tags` },
      { source: "/api/me/ignored-tags/:key", destination: `${apiOrigin}/api/me/ignored-tags/:key` },
      { source: "/api/posts", destination: `${apiOrigin}/api/posts` },
      { source: "/api/posts/author/:authorId", destination: `${apiOrigin}/api/posts/author/:authorId` },
      { source: "/api/posts/community/:communityId", destination: `${apiOrigin}/api/posts/community/:communityId` },
      { source: "/api/posts/:id", destination: `${apiOrigin}/api/posts/:id` },
      { source: "/api/posts/:id/comments", destination: `${apiOrigin}/api/posts/:id/comments` },
      { source: "/api/posts/:id/comments/:commentId", destination: `${apiOrigin}/api/posts/:id/comments/:commentId` },
      { source: "/api/communities", destination: `${apiOrigin}/api/communities` },
      { source: "/api/communities/:id", destination: `${apiOrigin}/api/communities/:id` },
      { source: "/api/communities/:id/membership", destination: `${apiOrigin}/api/communities/:id/membership` },
    ];
  },
};

export default config;
