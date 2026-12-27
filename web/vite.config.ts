import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

const port = Number(process.env.WEB_PORT ?? "3711");
const apiOrigin = process.env.SCOUT_API_ORIGIN ?? `http://127.0.0.1:${process.env.PORT ?? "3710"}`;

export default defineConfig({
  plugins: [react()],
  server: {
    port,
    strictPort: true,
    host: "127.0.0.1",
    proxy: {
      "/api": {
        target: apiOrigin,
        changeOrigin: false,
      },
    },
    watch: {
      ignored: ["**/.impeccable/**", "**/.front-check/**", "**/.local/**"],
    },
  },
  preview: {
    port,
    strictPort: true,
    host: "127.0.0.1",
  },
  build: {
    outDir: "dist",
    emptyOutDir: true,
  },
});
