// Plain JavaScript on purpose: the production image has no TypeScript to load a .ts config with.

const CSP_HEADER = [
  "default-src 'self'",
  "script-src 'self' 'unsafe-inline' 'unsafe-eval'",
  "style-src 'self' 'unsafe-inline'",
  "img-src 'self' data: blob:",
  "font-src 'self' data:",
  "connect-src 'self' ws: wss: http://localhost:* http://127.0.0.1:*",
  "media-src 'self' blob:",
  "frame-ancestors 'none'",
  "base-uri 'self'",
  "form-action 'self'",
].join("; ");

/** @type {import('next').NextConfig} */
const nextConfig = {
  distDir: process.env.NEXT_DIST_DIR || ".next",
  poweredByHeader: false,
  // Both would write their own notes for AI agents to frontend/AGENTS.md.
  agentRules: false,
  experimental: { agentUpgrade: false },
  // Dev only: hostnames (e.g. a LAN IP behind scripts/lan-share.sh) allowed to load
  // dev assets and hot-reload. Comma-separated; ignored by production builds.
  allowedDevOrigins: (process.env.NEXT_ALLOWED_DEV_ORIGINS || "")
    .split(",")
    .map((h) => h.trim())
    .filter(Boolean),
  async headers() {
    return [
      {
        source: "/:path*",
        headers: [
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "X-Frame-Options", value: "DENY" },
          { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
          {
            key: "Permissions-Policy",
            value: "camera=(self), microphone=(self), display-capture=(self), geolocation=(), payment=(), usb=()",
          },
          { key: "Content-Security-Policy", value: CSP_HEADER },
        ],
      },
    ];
  },
};

export default nextConfig;
