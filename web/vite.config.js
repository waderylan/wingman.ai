import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Development only: the app's API is served by the representative service.
export default defineConfig({
  plugins: [react()],
  build: { rollupOptions: { input: { main: "index.html", participant: "participant.html" } } },
  server: {
    proxy: { "/api": { target: "http://127.0.0.1:9200", headers: { Host: "localhost:9200" } } },
  },
});
