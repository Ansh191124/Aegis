// The geographic map: MapLibre draws the land, tracks and stations; PixiJS draws every train on a transparent canvas above it.
// It offers the same small surface as the plain canvas map in map.js, so the rest of the screen does not care which one is in use.
import "maplibre-gl/dist/maplibre-gl.css";
import { Map as MLMap, setWorkerUrl } from "maplibre-gl";
import "pixi.js/unsafe-eval"; // lets PixiJS compile its shaders without eval, so the page's CSP can forbid it
import { Application, Graphics, Sprite } from "pixi.js";

setWorkerUrl(new URL("./maplibre-worker.js", import.meta.url).href);

const DOT = { ok: 0x4ade80, warn: 0xfbbf24, bad: 0xff5d5d };
const KIND = { VB: 0x22d3ee, RJ: 0xf472b6, SF: 0xfbbf24, EX: 0xa3e635, PS: 0xc084fc, FR: 0x94a3b8 };
const KIND_NAME = { VB: "Vande Bharat", RJ: "Rajdhani", SF: "Superfast", EX: "Mail/Express", PS: "Passenger", FR: "Freight" };
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const mins = s => `${Math.round(s / 60)} min`;
const active = (wins, t) => (wins || []).some(w => w[0] <= t && t < w[1]);
const kindOf = (id, t) => (t && t.kind) || ({ E: "EX", R: "PS", F: "FR" })[id[0]] || "EX";

// Where is a train at time t? {node} when standing, else {seg, from, to, f}.
function locate(plan, t) {
  const v = plan.visits, n = v.length;
  if (t < v[0][1] || t >= v[n - 1][2]) return null;
  let lo = 0, hi = n - 1;
  while (lo < hi) { const mid = (lo + hi + 1) >> 1; if (v[mid][1] <= t) lo = mid; else hi = mid - 1; }
  if (t < v[lo][2] || lo === n - 1) return { node: v[lo][0], i: lo };
  const a = v[lo], b = v[lo + 1];
  return { seg: plan.segs[lo], from: a[0], to: b[0], f: Math.min(1, Math.max(0, (t - a[2]) / Math.max(1, b[1] - a[2]))), i: lo };
}

const HEAT = ["interpolate", ["linear"], ["coalesce", ["feature-state", "load"], 0], 0, "#344a5c", 35, "#3dbb9a", 70, "#e0b341", 100, "#f08a3e"];

export class GeoMap {
  static async create(host, tip, onSelect) {
    const g = new GeoMap(host, tip, onSelect);
    await g.init();
    return g;
  }
  constructor(host, tip, onSelect) {
    Object.assign(this, { host, tip, onSelect, S: null, opts: {}, dirty: true, t: 0, sel: null, hits: [], fitted: false, fs: {}, sfs: {}, sprites: new Map(), labels: new Map() });
  }

  async init() {
    const host = this.host;
    host.replaceChildren();
    host.__geo = this; // lets tests and the console reach the map
    const mapEl = Object.assign(document.createElement("div"), { className: "geo-base" });
    const overlay = Object.assign(document.createElement("div"), { className: "geo-labels" });
    host.append(mapEl);
    this.overlay = overlay;
    this.map = new MLMap({
      container: mapEl, attributionControl: false, minZoom: 3, maxZoom: 11, center: [79, 22], zoom: 4.2, dragRotate: false, pitchWithRotate: false, doubleClickZoom: true,
      style: { version: 8, sources: {}, layers: [{ id: "bg", type: "background", paint: { "background-color": "#091017" } }] },
    });
    this.map.touchZoomRotate.disableRotation();
    // Pixi: one transparent canvas over the map. We render only when something changed, so the ticker stays off.
    this.pixi = new Application();
    await this.pixi.init({ backgroundAlpha: 0, resizeTo: host, antialias: true, autoDensity: true, resolution: Math.min(2, window.devicePixelRatio || 1), preference: "webgl", autoStart: false });
    this.pixi.ticker.stop();
    const cv = this.pixi.canvas; cv.className = "geo-pixi"; host.append(cv, overlay);
    const mk = (r, a) => { const gr = new Graphics().circle(0, 0, r).fill({ color: 0xffffff, alpha: a }); const tx = this.pixi.renderer.generateTexture(gr); gr.destroy(); return tx; };
    this.tex = { dot: mk(6, 1), glow: mk(9, 0.16), ring: (() => { const gr = new Graphics().circle(0, 0, 11).stroke({ width: 2, color: 0xffffff }); const tx = this.pixi.renderer.generateTexture(gr); gr.destroy(); return tx; })() };
    this.trailG = new Graphics(); this.pathG = new Graphics();
    this.pixi.stage.addChild(this.pathG, this.trailG);
    this.layer = this.pixi.stage;
    await new Promise(res => (this.map.loaded() ? res() : this.map.once("load", res)));
    this.addLayers();
    // The trains must be drawn in the same animation callback in which MapLibre updates and paints its camera. Waiting for the
    // app's own frame loop put them one frame behind, which showed as trains trailing the track while panning or zooming.
    this.ready = true;
    this.map.on("move", () => this.draw());
    this.map.on("resize", () => { this.dirty = true; });
    new ResizeObserver(() => { this.map.resize(); this.dirty = true; }).observe(host);
    this.map.on("click", e => this.click(e));
    this.map.on("mousemove", e => this.hover(e));
    this.map.getCanvas().addEventListener("mouseleave", () => (this.tip.hidden = true));
  }

  addLayers() {
    const m = this.map, grat = { type: "FeatureCollection", features: [] };
    for (let lat = 5; lat <= 35; lat += 5) grat.features.push({ type: "Feature", properties: {}, geometry: { type: "LineString", coordinates: [[60, lat], [100, lat]] } });
    for (let lon = 65; lon <= 100; lon += 5) grat.features.push({ type: "Feature", properties: {}, geometry: { type: "LineString", coordinates: [[lon, 0], [lon, 40]] } });
    m.addSource("grat", { type: "geojson", data: grat });
    m.addLayer({ id: "grat", type: "line", source: "grat", paint: { "line-color": "#16242f", "line-width": 1 } });
    m.addSource("tracks", { type: "geojson", data: { type: "FeatureCollection", features: [] }, promoteId: "id" });
    m.addSource("stations", { type: "geojson", data: { type: "FeatureCollection", features: [] }, promoteId: "id" });
    const flag = k => ["boolean", ["feature-state", k], false];
    m.addLayer({ id: "closed-glow", type: "line", source: "tracks", paint: { "line-color": "#ff5d5d", "line-width": 11, "line-blur": 6, "line-opacity": ["case", flag("closed"), 0.5, 0], "line-offset": ["case", ["get", "one_way"], 2.2, 0] } });
    m.addLayer({ id: "tracks", type: "line", source: "tracks", layout: { "line-cap": "round" }, paint: {
      "line-color": ["case", flag("closed"), "#ff5d5d", flag("slow"), "#f2b441", flag("heat"), HEAT, "#3a5568"],
      "line-width": ["interpolate", ["linear"], ["zoom"], 3, ["case", ["get", "one_way"], 1.4, 2], 8, ["case", ["get", "one_way"], 2.2, 3.4]],
      "line-offset": ["case", ["get", "one_way"], 2.2, 0] } });
    m.addLayer({ id: "closed-dash", type: "line", source: "tracks", paint: { "line-color": "#0a1016", "line-width": 2.4, "line-dasharray": [1.5, 2.5], "line-opacity": ["case", flag("closed"), 1, 0], "line-offset": ["case", ["get", "one_way"], 2.2, 0] } });
    m.addLayer({ id: "stations", type: "circle", source: "stations", paint: {
      "circle-radius": ["interpolate", ["linear"], ["zoom"], 3, ["+", 2.5, ["*", 1.2, ["sqrt", ["get", "platforms"]]]], 8, ["+", 4, ["*", 2, ["sqrt", ["get", "platforms"]]]]],
      "circle-color": "#0b141b", "circle-stroke-width": ["case", ["get", "major"], 2, 1.4],
      "circle-stroke-color": ["case", flag("full"), "#ff5d5d", flag("lost"), "#f2b441", ["get", "major"], "#c9dbe8", "#6c8294"] } });
  }

  // ---- the same surface as MapView ----
  set(S) {
    this.S = S;
    this.node = Object.fromEntries(S.nodes.map(n => [n.id, n]));
    this.seg = Object.fromEntries(S.segments.map(s => [s.id, s]));
    const tr = { type: "FeatureCollection", features: S.segments.map(s => { const a = this.node[s.a], b = this.node[s.b]; return { type: "Feature", properties: { id: s.id, one_way: !!s.one_way }, geometry: { type: "LineString", coordinates: [[a.lon, a.lat], [b.lon, b.lat]] } }; }) };
    const st = { type: "FeatureCollection", features: S.nodes.map(n => ({ type: "Feature", properties: { id: n.id, platforms: n.platforms || 0.6, major: !!n.major }, geometry: { type: "Point", coordinates: [n.lon, n.lat] } })) };
    const key = S.scenario.label + S.segments.length;
    if (this.key !== key) {
      this.key = key; this.fs = {}; this.sfs = {};
      this.map.getSource("tracks").setData(tr); this.map.getSource("stations").setData(st);
      this.buildLabels();
      this.fitted = false;
    }
    if (!this.fitted) this.fit();
    this.dirty = true;
  }
  fit() {
    if (!this.S) return;
    const lons = this.S.nodes.map(n => n.lon), lats = this.S.nodes.map(n => n.lat);
    this.map.fitBounds([[Math.min(...lons), Math.min(...lats)], [Math.max(...lons), Math.max(...lats)]], { padding: 56, duration: 0 });
    this.fitted = true; this.dirty = true;
  }
  buildLabels() {
    this.overlay.replaceChildren(); this.labels.clear();
    for (const n of this.S.nodes) if (n.platforms) {
      const el = Object.assign(document.createElement("span"), { textContent: n.id, className: "geo-label" + (n.major ? " major" : "") });
      this.overlay.append(el); this.labels.set(n.id, el);
    }
  }
  px(n) { const p = this.map.project([n.lon, n.lat]); return [p.x, p.y]; }

  draw() {
    const S = this.S;
    if (!S || !this.ready) { this.dirty = true; return; }
    this.dirty = false;
    const { load, trails, labels, mode } = this.opts, t = this.t, thr = (S.kpi.on_time_threshold_min || 10) * 60, m = this.map;
    // track and station state goes to MapLibre as feature-state, and only when it changed
    for (const s of S.segments) {
      const closed = active(S.closures[s.id], t), slow = !closed && S.limits[s.id] != null && t >= S.now, heat = !closed && !slow && !!load, l = Math.round((S.load[s.id]?.load ?? 0) / 4) * 4;
      const sig = `${+closed}${+slow}${+heat}${l}`;
      if (this.fs[s.id] !== sig) { this.fs[s.id] = sig; m.setFeatureState({ source: "tracks", id: s.id }, { closed, slow, heat, load: l }); }
    }
    const nodePx = {}; for (const n of S.nodes) nodePx[n.id] = this.px(n);
    const stack = {}, standing = {}, dots = [];
    for (const id of Object.keys(S.plan)) {
      const p = S.plan[id], loc = locate(p, t);
      if (!loc) continue;
      let x, y, atNode = false, bx, by;
      if (loc.node) {
        const [nx, ny] = nodePx[loc.node], c = stack[loc.node] = (stack[loc.node] || 0) + 1, ang = c * 2.4, rad = c === 1 ? 0 : 5 + c * 0.7;
        x = nx + Math.cos(ang) * rad; y = ny + Math.sin(ang) * rad; atNode = true; standing[loc.node] = (standing[loc.node] || 0) + 1;
      } else {
        const a = nodePx[loc.from], b = nodePx[loc.to], d = Math.hypot(b[0] - a[0], b[1] - a[1]) || 1, off = this.seg[loc.seg].one_way ? 2.2 : 0;
        const ox = -(b[1] - a[1]) / d * off, oy = (b[0] - a[0]) / d * off; // to the right of the direction of travel, as MapLibre's line-offset does
        x = a[0] + (b[0] - a[0]) * loc.f + ox; y = a[1] + (b[1] - a[1]) * loc.f + oy;
        const back = locate(p, t - 420);
        if (back && back.seg === loc.seg) { const f0 = back.f; bx = a[0] + (b[0] - a[0]) * f0 + ox; by = a[1] + (b[1] - a[1]) * f0 + oy; }
      }
      const tr = S.trains[id], delay = p.visits[p.visits.length - 1][1] - tr.due, k = kindOf(id, tr);
      const col = mode === "kind" ? KIND[k] : delay <= thr ? DOT.ok : delay <= 1800 ? DOT.warn : DOT.bad;
      dots.push({ id, x, y, atNode, col, ring: mode === "kind" && delay > thr, bx, by, k, delay });
    }
    // trails and the selected train's route
    const tg = this.trailG.clear();
    if (trails) for (const d of dots) if (d.bx != null) tg.moveTo(d.bx, d.by).lineTo(d.x, d.y).stroke({ width: 2, color: d.col, alpha: 0.45 });
    const pg = this.pathG.clear(), sel = this.sel && S.plan[this.sel];
    if (sel) { sel.visits.forEach((v, i) => { const [x, y] = nodePx[v[0]]; i ? pg.lineTo(x, y) : pg.moveTo(x, y); }); pg.stroke({ width: 4, color: 0xffffff, alpha: 0.35 }); }
    // sprites: one pair per train, reused between frames
    const seen = new Set();
    for (const d of dots) {
      seen.add(d.id);
      let sp = this.sprites.get(d.id);
      if (!sp) {
        const dot = new Sprite(this.tex.dot), glow = new Sprite(this.tex.glow), ring = new Sprite(this.tex.ring);
        for (const s of [dot, glow, ring]) s.anchor.set(0.5);
        ring.tint = 0xff5d5d; sp = { dot, glow, ring }; this.sprites.set(d.id, sp); this.layer.addChild(glow, dot, ring);
      }
      const isSel = d.id === this.sel, sc = (d.atNode ? 0.55 : 0.8) * (isSel ? 1.6 : 1);
      sp.dot.position.set(d.x, d.y); sp.glow.position.set(d.x, d.y); sp.ring.position.set(d.x, d.y);
      sp.dot.scale.set(sc); sp.glow.scale.set(sc * (isSel ? 1.8 : 1)); sp.ring.scale.set(sc * 0.8);
      sp.dot.tint = isSel ? 0xffffff : d.col; sp.glow.tint = d.col; sp.ring.visible = d.ring;
      sp.dot.visible = sp.glow.visible = true;
    }
    for (const [id, sp] of this.sprites) if (!seen.has(id)) sp.dot.visible = sp.glow.visible = sp.ring.visible = false;
    this.pixi.render();
    // station state and labels
    for (const n of S.nodes) {
      if (!n.platforms) continue;
      const full = (standing[n.id] || 0) >= n.platforms, lost = (S.blocked[n.id] || []).some(w => w[0] <= t && t < w[1]), sig = `${+full}${+lost}`;
      if (this.sfs[n.id] !== sig) { this.sfs[n.id] = sig; m.setFeatureState({ source: "stations", id: n.id }, { full, lost }); }
      const el = this.labels.get(n.id), [x, y] = nodePx[n.id], show = labels && (n.major || m.getZoom() > 5.6);
      if (el) { el.style.display = show ? "" : "none"; if (show) el.style.transform = `translate(${x + 9}px,${y - 7}px)`; }
    }
    this.hits = dots;
  }

  // ---- pointing ----
  nearest(x, y) {
    let best = null, bd = 11;
    for (const d of this.hits) { const dd = Math.hypot(d.x - x, d.y - y); if (dd < bd) { bd = dd; best = { train: d.id }; } }
    if (best) return best;
    bd = 14;
    for (const n of this.S.nodes) { const [nx, ny] = this.px(n), dd = Math.hypot(nx - x, ny - y); if (dd < bd) { bd = dd; best = { node: n.id }; } }
    if (best) return best;
    bd = 7;
    for (const s of this.S.segments) {
      const [x1, y1] = this.px(this.node[s.a]), [x2, y2] = this.px(this.node[s.b]), dx = x2 - x1, dy = y2 - y1, l2 = dx * dx + dy * dy || 1;
      const f = Math.max(0, Math.min(1, ((x - x1) * dx + (y - y1) * dy) / l2)), dd = Math.hypot(x - (x1 + f * dx), y - (y1 + f * dy));
      if (dd < bd) { bd = dd; best = { seg: s.id }; }
    }
    return best;
  }
  click(e) {
    if (!this.S) return;
    const hit = this.nearest(e.point.x, e.point.y);
    this.onSelect(hit && hit.train ? hit.train : hit && hit.seg ? { seg: hit.seg } : hit && hit.node ? { node: hit.node } : null);
  }
  hover(e) {
    if (!this.S) return;
    const { x, y } = e.point, hit = this.nearest(x, y), S = this.S, tip = this.tip;
    this.map.getCanvas().style.cursor = hit ? "pointer" : "";
    if (!hit) { tip.hidden = true; return; }
    let html;
    if (hit.train) {
      const p = S.plan[hit.train], tr = S.trains[hit.train], late = p.visits[p.visits.length - 1][1] - tr.due;
      html = `<b>${esc(hit.train)}</b> · ${esc(KIND_NAME[kindOf(hit.train, tr)] || "")}<br>${esc(tr.name)}<br>${late > 60 ? `<span class="bad">forecast ${mins(late)} late</span>` : "on time"}`;
    } else if (hit.node) {
      const n = this.node[hit.node];
      html = `<b>${esc(n.name || n.id)}</b> ${n.platforms ? `(${esc(n.id)})<br>${n.platforms} platforms` : "<br>junction, trains pass without stopping"}`;
    } else {
      const s = this.seg[hit.seg], l = S.load[hit.seg] || {};
      html = `<b>${esc(s.id)}</b><br>${(s.length / 1000).toFixed(0)} km · ${s.one_way ? "one-way track" : "single track, both ways"}<br>${l.trains ?? 0} trains in the next 2 h · ${l.load ?? 0}% busy`;
    }
    tip.innerHTML = html; tip.hidden = false;
    const w = this.host.clientWidth; tip.style.left = Math.min(x + 14, w - 270) + "px"; tip.style.top = Math.max(4, y - 10) + "px";
  }
}
