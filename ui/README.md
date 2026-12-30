# UI libraries (build time only)

The browser screen uses three libraries. They are bundled into `../aegis/web/vendor/` and committed, so **running AEGIS needs no Node and no internet**. You only need Node to change a bundle.

| Library | Version | Used for | Licence |
| --- | --- | --- | --- |
| [MapLibre GL JS](https://maplibre.org) | 6.23.1 | The geographic map: land grid, tracks, stations | BSD-3-Clause |
| [PixiJS](https://pixijs.com) | 8.24.0 | Every moving train, drawn on a transparent WebGL canvas above the map | MIT |
| [React Flow (`@xyflow/react`)](https://reactflow.dev) | 13.1.0 | The Network graph view (with React 19.3.1) | MIT |
| [esbuild](https://esbuild.github.io) | 0.28.2 | Builds the bundles | MIT |

```bash
cd ui
npm ci --ignore-scripts      # exact versions from package-lock.json
npm run build                # writes ../aegis/web/vendor/*
```

Notes
- `src/twinmap.js` is the map (MapLibre + PixiJS). `src/topology.jsx` is the network graph (React Flow). Everything else in the screen is plain JavaScript in `aegis/web/`.
- The page's Content-Security-Policy stays `default-src 'self'`. MapLibre's worker is served from our own origin (`vendor/maplibre-worker.js`), and PixiJS is loaded through its `unsafe-eval` build, which compiles shaders without `eval`.
- There are no map tiles and nothing is fetched from another site. The land is a latitude and longitude grid, because the network's coordinates are approximate and a real basemap would suggest accuracy it does not have.
- If WebGL is not available, or the scenario has no coordinates, the screen falls back to the plain canvas map in `web/map.js`.
- The network graph is a view. Dragging a station changes the picture (saved in the browser), not the railway.
- MapLibre and PixiJS are large packages (tens of MB unpacked). Only the bundles, about 2.6 MB, are shipped.
