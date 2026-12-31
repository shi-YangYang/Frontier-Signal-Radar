import type { NextConfig } from "next";

/**
 * API traffic is proxied by app/api/[...path]/route.ts so that
 * FSR_API_BASE_URL is read at request time (not baked into the build).
 */
const nextConfig: NextConfig = {
  reactStrictMode: true,
  poweredByHeader: false,
  devIndicators: false,
};

export default nextConfig;
