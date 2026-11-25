import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Development only: the app's API is served by one person's representative (Alice's by default).
export default defineConfig({
  plugins: [react()],
  build: { rollupOptions: { input: { main: "index.html", participant: "participant.html" } } },
  server: {
    proxy: { "/api": { target: "http://127.0.0.1:9201", headers: { Host: "alice.localhost:9201" } } },
  },
});
