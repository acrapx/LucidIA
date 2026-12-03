// The pages are built into the Python package (src/lucidia/dashboard/dist), which the dashboard serves: a machine
// without Node runs the dashboard from the files built elsewhere. `npm run dev` serves them live and sends the API
// to a running dashboard (LUCIDIA_DASHBOARD, default the settings' port).
import { fileURLToPath, URL } from "node:url";
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

const dashboard = process.env.LUCIDIA_DASHBOARD ?? "http://127.0.0.1:9084";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: { alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) } },
  build: {
    outDir: fileURLToPath(new URL("../src/lucidia/dashboard/dist", import.meta.url)),
    emptyOutDir: true,
    chunkSizeWarningLimit: 1500,
  },
  server: {
    host: "127.0.0.1",
    proxy: { "/api": { target: dashboard, changeOrigin: true } },
  },
});
