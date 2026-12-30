// The network map: a canvas that draws tracks, stations and every train at the time it is given.
import { COLOR, KIND, esc, kindOf, locate, mins } from "./util.js";

const K = 33.5, COS = Math.cos(22 * Math.PI / 180);
const lerp = (a, b, f) => a + (b - a) * f;
const mix = (c1, c2, f) => c1.map((v, i) => Math.round(lerp(v, c2[i], f)));
const STOPS = [[0, [52, 74, 92]], [35, [61, 187, 154]], [70, [224, 179, 65]], [100, [240, 138, 62]]];
function heat(load) {
  const l = Math.max(0, Math.min(100, load));
  for (let i = 1; i < STOPS.length; i++) if (l <= STOPS[i][0]) {
    const [a, ca] = STOPS[i - 1], [b, cb] = STOPS[i];
    return `rgb(${mix(ca, cb, (l - a) / (b - a)).join(",")})`;
  }
  return "rgb(240,138,62)";
}
export const DOT = { ok: "#4ade80", warn: "#fbbf24", bad: "#ff5d5d" };
const active = (wins, t) => (wins || []).some(w => w[0] <= t && t < w[1]);

export class MapView {
  constructor(canvas, tip, onSelect) {
    Object.assign(this, { cv: canvas, ctx: canvas.getContext("2d"), tip, onSelect, S: null, k: 1, ox: 0, oy: 0, hits: [], sel: null, t: 0, opts: {}, dirty: true, fitted: false });
    new ResizeObserver(() => this.resize()).observe(canvas.parentElement);
    let drag = null;
    canvas.addEventListener("pointerdown", e => { drag = { x: e.clientX, y: e.clientY, ox: this.ox, oy: this.oy, moved: false }; canvas.setPointerCapture(e.pointerId); });
    canvas.addEventListener("pointermove", e => {
      if (drag) {
        const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
        if (Math.abs(dx) + Math.abs(dy) > 3) drag.moved = true;
        if (drag.moved) { this.ox = drag.ox + dx; this.oy = drag.oy + dy; this.dirty = true; this.tip.hidden = true; return; }
      }
      this.hover(e);
    });
    canvas.addEventListener("pointerup", e => { if (drag && !drag.moved) this.click(e); drag = null; });
    canvas.addEventListener("pointerleave", () => (this.tip.hidden = true));
    canvas.addEventListener("wheel", e => {
      e.preventDefault();
      const r = canvas.getBoundingClientRect(), x = e.clientX - r.left, y = e.clientY - r.top, f = Math.exp(-e.deltaY * 0.0015);
      const k2 = Math.max(this.k0 * 0.6, Math.min(this.k0 * 14, this.k * f));
      this.ox = x - (x - this.ox) * k2 / this.k; this.oy = y - (y - this.oy) * k2 / this.k; this.k = k2; this.dirty = true;
    }, { passive: false });
  }

  set(S) {
    this.S = S;
    this.node = Object.fromEntries(S.nodes.map(n => [n.id, n]));
    this.seg = Object.fromEntries(S.segments.map(s => [s.id, s]));
    this.geom = {};
    for (const s of S.segments) {
      const a = this.node[s.a], b = this.node[s.b], d = Math.hypot(b.x - a.x, b.y - a.y) || 1;
      this.geom[s.id] = { ax: a.x, ay: a.y, bx: b.x, by: b.y, nx: -(b.y - a.y) / d, ny: (b.x - a.x) / d };
    }
    if (!this.fitted) this.fit();
    this.dirty = true;
  }

  resize() {
    const r = this.cv.parentElement.getBoundingClientRect(), dpr = window.devicePixelRatio || 1;
    this.w = r.width; this.h = r.height;
    this.cv.width = Math.round(r.width * dpr); this.cv.height = Math.round(r.height * dpr);
    this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    if (this.S && !this.fitted) this.fit(); else this.dirty = true;
  }

  fit() {
    if (!this.S || !this.w) return;
    const xs = this.S.nodes.map(n => n.x), ys = this.S.nodes.map(n => n.y), pad = 46;
    const x0 = Math.min(...xs), x1 = Math.max(...xs), y0 = Math.min(...ys), y1 = Math.max(...ys);
    this.k = this.k0 = Math.min((this.w - pad * 2) / (x1 - x0 || 1), (this.h - pad * 2) / (y1 - y0 || 1));
    this.ox = (this.w - (x1 - x0) * this.k) / 2 - x0 * this.k;
    this.oy = (this.h - (y1 - y0) * this.k) / 2 - y0 * this.k;
    this.fitted = true; this.dirty = true;
  }

  px = (x, y) => [x * this.k + this.ox, y * this.k + this.oy];

  // Where a located train is on screen, with one-way tracks drawn side by side.
  at(loc, stack) {
    if (loc.node) {
      const n = this.node[loc.node], [x, y] = this.px(n.x, n.y), c = stack[loc.node] = (stack[loc.node] || 0) + 1;
      const ang = c * 2.4, rad = c === 1 ? 0 : 5 + c * 0.7;
      return [x + Math.cos(ang) * rad, y + Math.sin(ang) * rad, true];
    }
    const g = this.geom[loc.seg], s = this.seg[loc.seg], from = this.node[loc.from], to = this.node[loc.to];
    const off = s.one_way ? 2.6 / this.k : 0;
    const x = lerp(from.x, to.x, loc.f) + g.nx * off, y = lerp(from.y, to.y, loc.f) + g.ny * off;
    return [...this.px(x, y), false];
  }

  draw() {
    const S = this.S, c = this.ctx;
    if (!S || !this.w) return;
    this.dirty = false;
    const { load, trails, labels, mode } = this.opts, t = this.t, thr = (S.kpi.on_time_threshold_min || 10) * 60;
    c.clearRect(0, 0, this.w, this.h);
    if (S.scenario.geo) this.graticule(c);

    // tracks
    for (const s of S.segments) {
      const g = this.geom[s.id], off = s.one_way ? 2.6 : 0;
      const [x1, y1] = this.px(g.ax + g.nx * off / this.k, g.ay + g.ny * off / this.k), [x2, y2] = this.px(g.bx + g.nx * off / this.k, g.by + g.ny * off / this.k);
      const closed = active(S.closures[s.id], t), slow = S.limits[s.id] != null && t >= S.now;
      c.lineCap = "round";
      if (closed) { c.setLineDash([]); c.strokeStyle = "rgba(255,93,93,.28)"; c.lineWidth = 9; c.beginPath(); c.moveTo(x1, y1); c.lineTo(x2, y2); c.stroke(); }
      c.beginPath(); c.moveTo(x1, y1); c.lineTo(x2, y2);
      c.setLineDash(closed ? [3, 8] : []);
      c.strokeStyle = closed ? "#ff5d5d" : slow ? "#f2b441" : load ? heat(S.load[s.id]?.load ?? 0) : "#3a5568";
      c.lineWidth = closed ? 3 : s.one_way ? 1.8 : 2.6;
      c.stroke();
    }
    c.setLineDash([]);

    // trains
    const stack = {}, standing = {}, hits = [];
    const ids = Object.keys(S.plan);
    const sel = this.sel && S.plan[this.sel];
    if (sel) {
      c.beginPath(); let first = true;
      for (const v of sel.visits) { const n = this.node[v[0]]; const [x, y] = this.px(n.x, n.y); first ? c.moveTo(x, y) : c.lineTo(x, y); first = false; }
      c.strokeStyle = "rgba(255,255,255,.35)"; c.lineWidth = 4; c.stroke();
    }
    const dots = [];
    for (const id of ids) {
      const p = S.plan[id], loc = locate(p, t);
      if (!loc) continue;
      const [x, y, atNode] = this.at(loc, stack);
      if (atNode) standing[loc.node] = (standing[loc.node] || 0) + 1;
      const tr = S.trains[id], delay = p.visits[p.visits.length - 1][1] - tr.due, late = delay > thr;
      const col = mode === "kind" ? COLOR[kindOf(id, tr)] : delay <= thr ? DOT.ok : delay <= 1800 ? DOT.warn : DOT.bad;
      dots.push({ id, x, y, atNode, late: late && mode === "kind", col, loc });
    }
    if (trails) for (const d of dots) {
      if (d.atNode) continue;
      const back = locate(S.plan[d.id], t - 420);
      if (back && back.seg === d.loc.seg) {
        const [bx, by] = this.at(back, {});
        const gr = c.createLinearGradient(bx, by, d.x, d.y); gr.addColorStop(0, "transparent"); gr.addColorStop(1, d.col + "aa");
        c.strokeStyle = gr; c.lineWidth = 2; c.beginPath(); c.moveTo(bx, by); c.lineTo(d.x, d.y); c.stroke();
      }
    }

    // stations
    for (const n of S.nodes) {
      const [x, y] = this.px(n.x, n.y);
      if (!n.platforms) { c.fillStyle = "#6c8294"; c.beginPath(); c.arc(x, y, 3, 0, 7); c.fill(); continue; }
      const r = 3.5 + Math.sqrt(n.platforms) * 1.7, full = (standing[n.id] || 0) >= n.platforms;
      const lost = (S.blocked[n.id] || []).some(w => w[0] <= t && t < w[1]);
      c.fillStyle = "#0b141b"; c.strokeStyle = full ? "#ff5d5d" : lost ? "#f2b441" : n.major ? "#c9dbe8" : "#6c8294"; c.lineWidth = n.major ? 2 : 1.4;
      c.beginPath(); c.arc(x, y, r, 0, 7); c.fill(); c.stroke();
      if (standing[n.id]) { c.fillStyle = "#3dd6c655"; c.beginPath(); c.arc(x, y, r - 1, -1.57, -1.57 + 6.28 * Math.min(1, standing[n.id] / n.platforms)); c.lineTo(x, y); c.fill(); }
      if (labels && (n.major || this.k > this.k0 * 1.7)) {
        c.fillStyle = n.major ? "#e2edf5" : "#8aa0b1"; c.font = `${n.major ? 600 : 400} 11px system-ui`; c.textAlign = "left";
        c.fillText(n.id, x + r + 4, y + 4);
      }
    }
    for (const d of dots) {
      const isSel = d.id === this.sel, r = d.atNode ? 3.2 : 4.6;
      if (d.late) { c.strokeStyle = "#ff5d5d"; c.lineWidth = 1.6; c.beginPath(); c.arc(d.x, d.y, r + 3, 0, 7); c.stroke(); }
      c.shadowColor = d.col; c.shadowBlur = isSel ? 14 : 6; c.fillStyle = d.col;
      c.beginPath(); c.arc(d.x, d.y, isSel ? r + 2 : r, 0, 7); c.fill(); c.shadowBlur = 0;
      if (isSel) { c.strokeStyle = "#fff"; c.lineWidth = 2; c.stroke(); c.fillStyle = "#fff"; c.font = "600 12px system-ui"; c.fillText(d.id, d.x + 10, d.y - 8); }
      hits.push(d);
    }
    this.hits = hits;
  }

  graticule(c) {
    c.strokeStyle = "#16242f"; c.fillStyle = "#3d5463"; c.lineWidth = 1; c.font = "10px system-ui";
    for (let lat = 10; lat <= 30; lat += 5) { const [x0, y] = this.px((68 - 71) * K * COS, (29.5 - lat) * K), [x1] = this.px((92 - 71) * K * COS, 0); c.beginPath(); c.moveTo(x0, y); c.lineTo(x1, y); c.stroke(); c.fillText(`${lat}°N`, x0 + 4, y - 3); }
    for (let lon = 70; lon <= 90; lon += 5) { const [x, y0] = this.px((lon - 71) * K * COS, (29.5 - 31) * K), [, y1] = this.px(0, (29.5 - 9) * K); c.beginPath(); c.moveTo(x, y0); c.lineTo(x, y1); c.stroke(); c.fillText(`${lon}°E`, x + 3, y1 - 4); }
  }

  // ---- pointing ----

  where(e) { const r = this.cv.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top]; }

  nearest(x, y) {
    let best = null, bd = 11;
    for (const d of this.hits) { const dd = Math.hypot(d.x - x, d.y - y); if (dd < bd) { bd = dd; best = { train: d.id }; } }
    if (best) return best;
    bd = 14;
    for (const n of this.S.nodes) { const [nx, ny] = this.px(n.x, n.y), dd = Math.hypot(nx - x, ny - y); if (dd < bd) { bd = dd; best = { node: n.id }; } }
    if (best) return best;
    bd = 6;
    for (const s of this.S.segments) {
      const g = this.geom[s.id], [x1, y1] = this.px(g.ax, g.ay), [x2, y2] = this.px(g.bx, g.by), dx = x2 - x1, dy = y2 - y1, l2 = dx * dx + dy * dy || 1;
      const f = Math.max(0, Math.min(1, ((x - x1) * dx + (y - y1) * dy) / l2)), dd = Math.hypot(x - (x1 + f * dx), y - (y1 + f * dy));
      if (dd < bd) { bd = dd; best = { seg: s.id }; }
    }
    return best;
  }

  click(e) {
    const [x, y] = this.where(e), hit = this.nearest(x, y);
    this.onSelect(hit && hit.train ? hit.train : hit && hit.seg ? { seg: hit.seg } : hit && hit.node ? { node: hit.node } : null);
  }

  hover(e) {
    if (!this.S) return;
    const [x, y] = this.where(e), hit = this.nearest(x, y), S = this.S, tip = this.tip;
    if (!hit) { tip.hidden = true; return; }
    let html;
    if (hit.train) {
      const p = S.plan[hit.train], tr = S.trains[hit.train], late = p.visits[p.visits.length - 1][1] - tr.due;
      html = `<b>${esc(hit.train)}</b> · ${esc(KIND[kindOf(hit.train, tr)] || "")}<br>${esc(tr.name)}<br>${late > 60 ? `<span class="bad">forecast ${mins(late)} late</span>` : "on time"}`;
    } else if (hit.node) {
      const n = this.node[hit.node];
      html = `<b>${esc(n.name || n.id)}</b> ${n.platforms ? `(${esc(n.id)})<br>${n.platforms} platforms` : "<br>junction, trains pass without stopping"}`;
    } else {
      const s = this.seg[hit.seg], l = S.load[hit.seg] || {};
      html = `<b>${esc(s.id)}</b><br>${(s.length / 1000).toFixed(0)} km · ${s.one_way ? "one-way track" : "single track, both ways"}<br>${l.trains ?? 0} trains in the next 2 h · ${l.load ?? 0}% busy`;
    }
    tip.innerHTML = html; tip.hidden = false;
    const r = this.cv.getBoundingClientRect(); tip.style.left = Math.min(x + 14, r.width - 270) + "px"; tip.style.top = Math.max(4, y - 10) + "px";
  }
}
