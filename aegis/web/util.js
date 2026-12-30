export const KIND = { VB: "Vande Bharat", RJ: "Rajdhani", SF: "Superfast", EX: "Mail/Express", PS: "Passenger", FR: "Freight" };
export const COLOR = { VB: "#22d3ee", RJ: "#f472b6", SF: "#fbbf24", EX: "#a3e635", PS: "#c084fc", FR: "#94a3b8" };
// Synthetic scenarios have no categories: their ids start with E, R or F.
export const kindOf = (id, t) => (t && t.kind) || ({ E: "EX", R: "PS", F: "FR" })[id[0]] || "EX";

export const hm = s => `${String(Math.floor(s % 86400 / 3600)).padStart(2, "0")}:${String(Math.floor(s % 3600 / 60)).padStart(2, "0")}`;
export const day = s => Math.floor(s / 86400) + 1;
export const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
export const mins = s => `${Math.round(s / 60)} min`;
export const dur = s => s >= 3600 ? `${Math.floor(s / 3600)} h ${String(Math.round(s % 3600 / 60)).padStart(2, "0")} min` : `${Math.round(s / 60)} min`;

export function h(tag, attrs, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (k === "class") e.className = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (v !== false && v != null) e.setAttribute(k, v === true ? "" : v);
  }
  for (const k of kids.flat(Infinity)) if (k != null && k !== false) e.append(k.nodeType ? k : document.createTextNode(String(k)));
  return e;
}

let toastTimer;
export function toast(msg, bad = false) {
  const t = document.getElementById("toast");
  t.textContent = msg;
  t.className = "show" + (bad ? " err" : "");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (t.className = ""), bad ? 6000 : 3500);
}

// Where is a train at time t? Returns {node} when standing at a station or junction, or {seg, from, to, f}.
export function locate(plan, t) {
  const v = plan.visits, n = v.length;
  if (t < v[0][1] || t >= v[n - 1][2]) return null;
  let lo = 0, hi = n - 1;
  while (lo < hi) { const mid = (lo + hi + 1) >> 1; if (v[mid][1] <= t) lo = mid; else hi = mid - 1; }
  if (t < v[lo][2] || lo === n - 1) return { node: v[lo][0], i: lo };
  const a = v[lo], b = v[lo + 1];
  return { seg: plan.segs[lo], from: a[0], to: b[0], f: Math.min(1, Math.max(0, (t - a[2]) / Math.max(1, b[1] - a[2]))), i: lo };
}
