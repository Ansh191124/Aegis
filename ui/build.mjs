// Bundles the three libraries into static files that the Python server serves as they are.
// Run:  cd ui && npm install --ignore-scripts && npm run build
import { build } from "esbuild";
import { copyFileSync, mkdirSync } from "node:fs";

const out = "../aegis/web/vendor";
mkdirSync(out, { recursive: true });
await build({
  entryPoints: { twinmap: "src/twinmap.js", topology: "src/topology.jsx" },
  outdir: out, bundle: true, format: "esm", minify: true, sourcemap: false, target: "es2020",
  jsx: "automatic", loader: { ".css": "css" }, define: { "process.env.NODE_ENV": '"production"' }, legalComments: "linked", logLevel: "info",
});
// MapLibre runs its parsing in a worker. It is served from our own origin as a .js file so the CSP can stay "self".
copyFileSync("node_modules/maplibre-gl/dist/maplibre-gl-worker.mjs", out + "/maplibre-worker.js");
