/** Next.js config.
 * All /api/* calls are proxied to the FastAPI backend, so the browser talks to one origin
 * and the session cookie stays first-party. BACKEND_URL is server-side only.
 */
const backend = process.env.BACKEND_URL || "http://localhost:8000";

const securityHeaders = [
  { key: "X-Content-Type-Options", value: "nosniff" },
  { key: "X-Frame-Options", value: "DENY" },
  { key: "Referrer-Policy", value: "no-referrer" },
  {
    key: "Content-Security-Policy",
    value: [
      "default-src 'self'",
      // Google Picker / Identity Services are the only third-party scripts.
      "script-src 'self' 'unsafe-inline' https://apis.google.com https://accounts.google.com",
      "frame-src https://docs.google.com https://accounts.google.com https://content.googleapis.com",
      "connect-src 'self' https://accounts.google.com https://www.googleapis.com",
      "img-src 'self' data: https://*.googleusercontent.com https://ssl.gstatic.com",
      "style-src 'self' 'unsafe-inline'",
    ].join("; "),
  },
];

export default {
  output: "standalone",
  reactStrictMode: true,
  poweredByHeader: false,
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${backend}/api/:path*` }];
  },
  async headers() {
    return [{ source: "/:path*", headers: securityHeaders }];
  },
};
