import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

const api = `http://127.0.0.1:${process.env.AETHER6_PORT ?? 8000}`;

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    host: "127.0.0.1",
    port: 5173,
    strictPort: true,
    proxy: { "/api": api, "/ws": { target: api, ws: true } },
  },
  build: { chunkSizeWarningLimit: 700 },
  test: { include: ["src/**/*.test.ts"] },
});
