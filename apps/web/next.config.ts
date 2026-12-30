import type { NextConfig } from "next";

const api = process.env.GEOTWIN_API_URL ?? "http://127.0.0.1:8100";

const config: NextConfig = {
  output: "standalone",
  outputFileTracingRoot: __dirname,
  poweredByHeader: false,
  devIndicators: false,
  reactStrictMode: true,
  // Development only. In the Docker deployment nginx routes /api before it reaches Next.js.
  rewrites: async () => [{ source: "/api/:path*", destination: `${api}/api/:path*` }],
};

export default config;
