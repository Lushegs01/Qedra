import type { NextConfig } from "next";

const config: NextConfig = {
  poweredByHeader: false,
  // Self-contained server bundle for the container image (docker/dashboard.Dockerfile); `next dev` is unaffected.
  output: "standalone",
  // The dashboard calls the QEDRA API and the Guard gateway from the server only, so tokens never reach the browser.
  serverExternalPackages: [],
};

export default config;
