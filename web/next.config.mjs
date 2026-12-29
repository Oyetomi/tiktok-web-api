import { PHASE_DEVELOPMENT_SERVER } from "next/constants.js";

const DEMO = process.env.NEXT_PUBLIC_DEMO === "1"; // the version on GitHub Pages, with saved examples
const API = process.env.TIKTOKRAPI_APP || "http://127.0.0.1:8420";

/** @returns {import('next').NextConfig} */
export default (phase) => ({
  // The finished app is plain files that `tiktokrapi app` serves. Nobody who installs it needs Node.
  ...(phase === PHASE_DEVELOPMENT_SERVER
    ? { rewrites: async () => [{ source: "/api/:path*", destination: `${API}/api/:path*` }] }
    : { output: "export", ...(DEMO ? { distDir: "out-demo", basePath: "/tiktok-web-api", trailingSlash: true } : { distDir: "out" }) }),
  env: { NEXT_PUBLIC_DEMO: DEMO ? "1" : "" }, // always set, so each version leaves out the other one's code
  // The same source gives the same files, so a rebuild only changes what changed.
  generateBuildId: () => "app",
  outputFileTracingRoot: import.meta.dirname,
  turbopack: { root: import.meta.dirname },
  devIndicators: false,
  images: { unoptimized: true },
  experimental: { optimizePackageImports: ["@phosphor-icons/react"] },
});
