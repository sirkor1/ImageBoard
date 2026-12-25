import type { NextConfig } from "next";

const apiOrigin = new URL(process.env.IMAGEBOARD_API_URL ?? "http://localhost:5208").origin;

const config: NextConfig = {
  agentRules: false,
  experimental: { agentUpgrade: false },
  async redirects() {
    return [{ source: "/", destination: "/register", permanent: false }];
  },
  async rewrites() {
    return [{ source: "/api/identity/accounts", destination: `${apiOrigin}/api/identity/accounts` }];
  },
};

export default config;
