import type { NextConfig } from "next";

const config: NextConfig = {
  poweredByHeader: false,
  // The dashboard calls the QEDRA API and the Guard gateway from the server only, so tokens never reach the browser.
  serverExternalPackages: [],
};

export default config;
