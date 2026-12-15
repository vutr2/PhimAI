import path from "node:path";
import type { NextConfig } from "next";

const isDev = process.env.NODE_ENV !== "production";

// Baseline CSP. 'unsafe-inline' scripts are required by Next.js without a nonce; a nonce-based
// strict CSP is a P10b hardening item (docs/implementation-status.md).
// Descope hosts are the ones Descope documents for projects without a custom domain
// (docs.descope.com/security-best-practices/content-security-policy, checked 2026-12-11).
// With a custom auth domain (auth.<domain>) connect-src/img-src switch to that host (ADR 0006).
const descope = {
  script: "https://descopecdn.com https://static.descope.com https://cdn.jsdelivr.net",
  connect: "https://api.descope.com https://static.descope.com",
  img: "https://static.descope.com",
  font: "https://fonts.gstatic.com https://descopecdn.com",
  style: "https://fonts.googleapis.com",
};

const contentSecurityPolicy = [
  "default-src 'self'",
  `script-src 'self' 'unsafe-inline'${isDev ? " 'unsafe-eval'" : ""} ${descope.script}`,
  `style-src 'self' 'unsafe-inline' ${descope.style}`,
  `img-src 'self' data: blob: ${descope.img}`,
  `font-src 'self' data: ${descope.font}`,
  `connect-src 'self' ${descope.connect}`,
  "media-src 'self' blob:",
  "object-src 'none'",
  "base-uri 'self'",
  "form-action 'self'",
  "frame-ancestors 'none'",
].join("; ");

const nextConfig: NextConfig = {
  output: "standalone",
  // Monorepo root, so standalone tracing includes the workspace packages.
  outputFileTracingRoot: path.resolve(process.cwd(), "../.."),
  poweredByHeader: false,
  reactStrictMode: true,
  async headers() {
    return [
      {
        source: "/:path*",
        headers: [
          { key: "Content-Security-Policy", value: contentSecurityPolicy },
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "X-Frame-Options", value: "DENY" },
          { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
          { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=()" },
        ],
      },
    ];
  },
};

export default nextConfig;
