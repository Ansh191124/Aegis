// The time-distance chart. Distance runs down the page, time across it. A train is a line; a steep line is
// a fast train, a flat stretch is a train standing at a station, and a crowd of flat lines is a queue.
import { COLOR, hm, kindOf } from "./util.js";

const IN = { // corridors of the Indian scenario, as station codes in order
  "Delhi to Mumbai (west)": ["NDLS", "MTJ", "KOTA", "RTM", "BRC", "ST", "BCT"],
  "Delhi to Howrah (east)": ["NDLS", "CNB", "PRYJ", "DDU", "GAYA", "DHN", "ASN", "HWH"],
  "Delhi to Chennai (south)": ["NDLS", "MTJ", "AGC", "GWL", "JHS", "BPL", "ET", "NGP", "BPQ", "WL", "BZA", "GDR", "MAS"],
  "Mumbai to Chennai": ["CSMT", "DR", "KYN", "PUNE", "SUR", "RC", "GTL", "RU", "MAS"],
  "Mumbai to Howrah (via Nagpur)": ["CSMT", "DR", "KYN", "BSL", "NGP", "R", "TATA", "KGP", "HWH"],
};

export function corridors(S) {
  if (S.scenario.network === "india") return IN;
  const out = {};
  for (const [L, name] of [["N", "Northern line"], ["S", "Southern line"]]) {
    out[name] = S.nodes.filter(n => n.id[0] === L && n.platforms).sort((a, b) => a.x - b.x).map(n => n.id);
  }
  return out;
}

export function drawMarey(cv, S, nodes, now, win, sel) {
  const dpr = window.devicePixelRatio || 1, w = cv.clientWidth, hgt = cv.clientHeight;
  if (!w || !hgt) return null;
  if (cv.width !== Math.round(w * dpr)) { cv.width = Math.round(w * dpr); cv.height = Math.round(hgt * dpr); }
  const c = cv.getContext("2d"); c.setTransform(dpr, 0, 0, dpr, 0, 0); c.clearRect(0, 0, w, hgt);
  const L = 54, R = 10, T = 8, B = 20, W = w - L - R, H = hgt - T - B;

  const segLen = {};
  for (const s of S.segments) segLen[s.a + ">" + s.b] = segLen[s.b + ">" + s.a] = s.length;
  const y = {}; let km = 0;
  nodes.forEach((n, i) => { if (i) km += (segLen[nodes[i - 1] + ">" + n] || 80000) / 1000; y[n] = km; });
  const Y = n => T + (y[n] / (km || 1)) * H;
  const t0 = now - win * 0.25, t1 = t0 + win, X = t => L + (t - t0) / win * W;

  c.font = "10px system-ui"; c.textAlign = "right"; c.lineWidth = 1;
  for (const n of nodes) { c.strokeStyle = "#1b2a35"; c.beginPath(); c.moveTo(L, Y(n)); c.lineTo(L + W, Y(n)); c.stroke(); c.fillStyle = "#8aa0b1"; c.fillText(n, L - 6, Y(n) + 3); }
  c.textAlign = "center";
  const step = win > 43200 ? 7200 : win > 21600 ? 3600 : 1800;
  for (let t = Math.ceil(t0 / step) * step; t < t1; t += step) { c.strokeStyle = "#14212b"; c.beginPath(); c.moveTo(X(t), T); c.lineTo(X(t), T + H); c.stroke(); c.fillStyle = "#6c8294"; c.fillText(hm(t), X(t), hgt - 6); }

  for (const [sid, wins] of Object.entries(S.closures)) {
    const s = S.segments.find(q => q.id === sid);
    if (!s || !(s.a in y) || !(s.b in y)) continue;
    for (const [a, b] of wins) { if (b < t0 || a > t1) continue; c.fillStyle = "#ff5d5d30"; c.fillRect(X(Math.max(a, t0)), Math.min(Y(s.a), Y(s.b)), X(Math.min(b, t1)) - X(Math.max(a, t0)), Math.abs(Y(s.b) - Y(s.a))); }
  }

  const lines = [];
  for (const id in S.plan) {
    const v = S.plan[id].visits;
    if (v[v.length - 1][2] < t0 || v[0][1] > t1) continue;
    const pts = [];
    let prevIn = false;  // a gap (null) marks where the train leaves the corridor
    for (let i = 0; i < v.length; i++) {
      const inside = v[i][0] in y;
      if (!inside) { prevIn = false; continue; }
      if (!prevIn && pts.length) pts.push(null);
      pts.push([X(v[i][1]), Y(v[i][0])], [X(v[i][2]), Y(v[i][0])]);
      prevIn = true;
    }
    if (pts.filter(Boolean).length < 2) continue;
    lines.push({ id, pts });
  }
  for (const pass of [0, 1]) for (const { id, pts } of lines) {
    if ((id === sel) !== !!pass) continue;
    c.strokeStyle = id === sel ? "#ffffff" : COLOR[kindOf(id, S.trains[id])]; c.lineWidth = id === sel ? 2.4 : 1; c.globalAlpha = id === sel ? 1 : 0.8; c.beginPath();
    let pen = false;
    for (const p of pts) { if (!p) { pen = false; continue; } pen ? c.lineTo(p[0], p[1]) : c.moveTo(p[0], p[1]); pen = true; }
    c.stroke();
  }
  c.globalAlpha = 1;
  const nx = X(now); c.strokeStyle = "#3dd6c6"; c.lineWidth = 1.5; c.beginPath(); c.moveTo(nx, T); c.lineTo(nx, T + H); c.stroke();
  c.fillStyle = "#3dd6c6"; c.textAlign = "left"; c.fillText("now", nx + 3, T + 10);
  return { X, Y, lines, L, T, W, H, t0, t1 };
}

export function hist(el, counts) {
  const labels = ["on time", "1–10 m", "10–30 m", "30–60 m", "1–2 h", "2 h+"], max = Math.max(1, ...counts);
  el.replaceChildren(...counts.map((n, i) => {
    const d = document.createElement("div"), b = document.createElement("i");
    b.style.height = Math.max(2, 64 * n / max) + "px";
    d.append(b, document.createTextNode(`${n}`), document.createElement("br"), document.createTextNode(labels[i]));
    d.title = `${n} trains: ${labels[i]}`;
    return d;
  }));
}
