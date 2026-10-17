import path from "path";
import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // มี lockfile อื่นอยู่นอกโปรเจกต์นี้ (เช่น ~/package-lock.json) ทำให้ Next เดา root ผิด — ระบุตรงๆ
  turbopack: {
    root: path.join(__dirname),
  },
};

export default nextConfig;
