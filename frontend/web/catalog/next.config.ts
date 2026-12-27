import type { NextConfig } from "next";

// Иначе Next.js поднимется до ../next.config.ts и перенаправит / на /register.
const config: NextConfig = {
  agentRules: false,
  experimental: { agentUpgrade: false },
};

export default config;
