/// <reference types="vitest/config" />
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

// In development the API is proxied, so the browser talks to one origin (no CORS setup) and the
// frontend never needs to know where the backend lives or hold any secret.
export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    // 5180 + strictPort: the default 5173 is commonly taken by other Vite projects, and Vite would
    // silently hop to another port; failing loudly is safer than serving the wrong app.
    port: 5180,
    strictPort: true,
    // Explicit IPv4 loopback: "localhost" can resolve to IPv6 only, so the address would differ from the
    // proxy target and could collide with other local dev servers. Open http://127.0.0.1:5180
    host: "127.0.0.1",
    proxy: {
      "/api": { target: process.env.VITE_API_PROXY ?? "http://127.0.0.1:8000", changeOrigin: true },
    },
  },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./src/test/setup.ts"],
    css: false,
  },
});
