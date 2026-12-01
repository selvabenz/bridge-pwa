import { defineConfig } from "vite";
import { svelte } from "@sveltejs/vite-plugin-svelte";
import { resolve } from "node:path";

/** The phone app (#1): a third, browser-only entry that the desktop engine's
 *  remote-control server serves at "/". It shares nothing with Tauri at
 *  runtime. It builds into `src-tauri/remote-ui/`, which tauri.conf.json ships
 *  as a resource beside `resources/` (remote_control.default_ui_dir finds it
 *  there, and in a source checkout). */
export default defineConfig({
  root: resolve(__dirname, "remote"),
  base: "./",
  plugins: [svelte({ configFile: resolve(__dirname, "svelte.config.js") })],
  build: {
    outDir: resolve(__dirname, "src-tauri/remote-ui"),
    emptyOutDir: true,
  },
});
