import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    // In compose the API is the `backend` service; override with API_URL elsewhere.
    proxy: { "/api": process.env.API_URL ?? "http://backend:8000" },
  },
});
