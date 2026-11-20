import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// https://vitejs.dev/config/
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/api": {
        target: "http://localhost:8000",
        changeOrigin: true,
      },
    },
  },
  // Frontend unit tests (npm test). API calls are mocked; no backend needed.
  test: {
    environment: "jsdom",
    setupFiles: "./src/test/setup.js",
  },
});
