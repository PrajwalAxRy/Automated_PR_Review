import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  allowedDevOrigins: ["10.138.152.220"],
  images: {
    // GitHub avatars rendered in the dashboard header.
    remotePatterns: [new URL("https://avatars.githubusercontent.com/**")],
  },
};

export default nextConfig;
