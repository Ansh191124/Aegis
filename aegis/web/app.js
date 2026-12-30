// The control-room screen. The server owns the truth; this file draws it and sends the operator's requests.
import { NeedKey, connect, get, post, setKey } from "./api.js";
import { corridors, drawMarey, hist } from "./charts.js";
import { DOT, MapView } from "./map.js";
import { COLOR, KIND, day, dur, esc, h, hm, kindOf, locate, mins, toast } from "./util.js";
import { learn } from "./learn.js";
import { firstVisit, startTour } from "./tour.js";

const $ = id => document.getElementById(id);
let S = null, info = null, serverClock = 0, wall = 0, view = null, sel = null, detail = null, refreshing = false, again = false;
let map = new MapView($("map"), $("tip"), onPick);
let mareyGeo = null;

// The geographic map (MapLibre for the land and track, PixiJS for the trains) is loaded only when the scenario has coordinates.
// If it cannot start (no WebGL, say), the plain canvas map above keeps working.
async function upgradeMap() {
  if (!S.scenario.geo || map.isGeo || upgradeMap.tried) return;
  upgradeMap.tried = true;
  try {
    document.head.append(h("link", { rel: "stylesheet", href: "/static/vendor/twinmap.css" }));
    const { GeoMap } = await import("/static/vendor/twinmap.js");
    $("geo").hidden = false; $("map").hidden = true;
    const g = await GeoMap.create($("geo"), $("tip"), onPick);
    g.isGeo = true; g.sel = map.sel; map = g; mapOpts(); map.set(S); map.dirty = true;
  } catch (e) {
    console.warn("Geographic map unavailable, using the plain map:", e);
    $("geo").hidden = true; $("map").hidden = false;
  }
}

// ---------- clock ----------
const clockNow = () => !S ? 0 : S.playing ? Math.min(S.scenario.horizon, serverClock + (performance.now() - wall) / 1000 * S.speed) : serverClock;
const viewT = () => view ?? clockNow();

// ---------- talking to the server ----------
async function act(fn, ok) {
  try {
    let r;
    try { r = await fn(); } catch (e) {
      if (!(e instanceof NeedKey) || !(await askKey())) throw e;
      r = await fn();
    }
    if (ok) toast(typeof ok === "function" ? ok(r) : ok);
    return r;
  } catch (e) { toast(e.message, true); return null; }
}
function askKey() {
  const d = $("keydlg");
  return new Promise(res => {
    d.addEventListener("close", () => { if (d.returnValue === "ok" && $("keyin").value) { setKey($("keyin").value); res(true); } else res(false); }, { once: true });
    $("keyin").value = ""; d.showModal();
  });
}

async function refresh() {
  if (refreshing) { again = true; return; }
  refreshing = true;
  try {
    S = await get("/api/state");
    serverClock = S.clock; wall = performance.now();
    map.set(S);
    paint();
    upgradeMap();
  } catch (e) { toast("Cannot reach the twin: " + e.message, true); }
  refreshing = false;
  if (again) { again = false; refresh(); }
}
let debounce;
const soon = () => { clearTimeout(debounce); debounce = setTimeout(refresh, 120); };

connect(m => {
  if (m.type === "tick" && S) { serverClock = m.clock; wall = performance.now(); S.playing = m.playing; S.speed = m.speed; }
  else if (m.type === "changed" || (m.type === "hello" && S && m.rev !== S.rev)) soon();
}, up => $("scn").style.opacity = up ? 1 : 0.5);

// ---------- painting the whole screen from the state ----------
function paint() {
  $("scn").textContent = `${S.scenario.label} · ${Object.keys(S.plan).length} trains`;
  $("livebadge").hidden = !S.live; $("live").checked = S.live;
  $("play").textContent = S.playing ? "Pause" : "Play";
  if ($("speed").value !== String(S.speed) && [...$("speed").options].some(o => o.value === String(S.speed))) $("speed").value = String(S.speed);
  const sc = $("scrub"); sc.max = S.scenario.horizon;
  const k = S.kpi, tone = (v, a, b) => v >= a ? "ok" : v >= b ? "warn" : "bad";
  $("kpis").replaceChildren(
    kpi("On time", k.on_time_pct + "%", tone(k.on_time_pct, 90, 75), `A train counts as on time if it is within ${k.on_time_threshold_min} minutes of its schedule`),
    kpi("Avg delay", k.avg_delay_min + " min", k.avg_delay_min < 3 ? "ok" : k.avg_delay_min < 10 ? "warn" : "bad", "How late the average train is expected to arrive"),
    kpi("Moving now", k.running, "", `${k.running_late} of them are running late`));
  const rej = S.log.filter(e => e.event === "rejected").length;
  $("safety").className = "safety"; $("safety").innerHTML = `Safety check <b>✓</b>${rej ? ` · ${rej} unsafe plan${rej > 1 ? "s" : ""} refused` : ""}`;
  mapOpts();
  legend(); story(); alerts(); overview(); trainsTable(); disruptTargets(); incidentLog(); recover(); aiStatic();
  buildCorridors(); $("jobdot").hidden = S.job.status !== "running";
  if (graphOn) updateGraph();
  if (screen === "conflicts") { clearTimeout(cfTimer); cfTimer = setTimeout(loadConflicts, 400); }
  map.dirty = true; mareyDirty = true;
}
const kpi = (label, value, tone, sub) => h("div", { class: "kpi " + tone, title: sub }, h("small", {}, label), h("span", {}, value));

function legend() {
  const dot = (c, t) => h("span", {}, h("i", { style: `background:${c}` }), t);
  const ln = (c, t, dash) => h("span", {}, h("i", { class: "ln" + (dash ? " dash" : ""), style: `--c:${c}` }), t);
  let trains;
  if ($("colorMode").value === "kind") {
    const kinds = [...new Set(Object.entries(S.trains).map(([id, t]) => kindOf(id, t)))].sort();
    trains = [...kinds.map(k => dot(COLOR[k], KIND[k] || k)), h("span", { class: "mut" }, "red ring = late")];
  } else trains = [dot(DOT.ok, `on time (within ${S.kpi.on_time_threshold_min} min)`), dot(DOT.warn, "up to 30 min late"), dot(DOT.bad, "over 30 min late")];
  $("legend").replaceChildren(
    h("div", { class: "lrow" }, h("small", {}, "Trains"), ...trains),
    h("div", { class: "lrow" }, h("small", {}, "Track"), ln("#3dbb9a", "quiet"), ln("#f08a3e", "packed"), ln("#ff5d5d", "closed", true), ln("#f2b441", "slow")));
}

function alerts() {
  const t = clockNow(), out = [];
  for (const [sid, ws] of Object.entries(S.closures)) for (const w of ws) if (w[0] <= t && t < w[1]) out.push(h("span", { class: "alert" }, `✕ ${sid} closed until ${hm(w[1])}`));
  const slow = Object.keys(S.limits).length;
  if (slow) out.push(h("span", { class: "alert slow" }, `⚠ ${slow} segment${slow > 1 ? "s" : ""} under a speed restriction`));
  for (const [n, ws] of Object.entries(S.blocked)) for (const w of ws) if (w[0] <= t && t < w[1]) out.push(h("span", { class: "alert plat" }, `▣ ${n}: ${w[2]} platform out until ${hm(w[1])}`));
  $("alerts").hidden = !out.length; $("alerts").replaceChildren(...out);
}

// ---------- the story bar: what is happening, in plain words, and the one next step ----------
const PLAN = { wait: "Do nothing", reroute: "Send trains round", optimize: "Smart reorder" };
const tot = sec => sec >= 7200 ? `${Math.round(sec / 3600).toLocaleString()} hours` : `${Math.round(sec / 60)} min`;
const lastIdx = (a, f) => { for (let i = a.length - 1; i >= 0; i--) if (f(a[i])) return i; return -1; };
function incText(e) {
  const some = o => { const k = Object.keys(o || {}); return k.slice(0, 2).join(", ") + (k.length > 2 ? ` and ${k.length - 2} more` : ""); };
  const parts = [];
  if (e.close && Object.keys(e.close).length) parts.push(`${some(e.close)} closed`);
  if (e.slow && Object.keys(e.slow).length) parts.push(`${some(e.slow)} slowed`);
  if (e.block && Object.keys(e.block).length) parts.push(`platform out at ${some(e.block)}`);
  if (e.delay && Object.keys(e.delay).length) parts.push(`${some(e.delay)} held`);
  const what = parts.join(", ") || "something went wrong";
  return e.note ? e.note[0].toUpperCase() + e.note.slice(1) + ", " + what : what[0].toUpperCase() + what.slice(1);
}
function fixInfo() {
  const best = [...S.proposals].filter(p => !p.violations).sort((a, b) => a.cost - b.cost)[0];
  return { wait: S.proposals.find(p => p.method === "wait"), best };
}
function verdict() {
  const { wait, best } = fixInfo();
  if (!best || !wait) return null;
  if (best.method === "wait") return { head: "Doing nothing is already the best option here.", sub: "The cleverer plans did not beat letting trains queue in their planned order." };
  return { head: `Best fix: ${PLAN[best.method]}. It cuts the total delay from ${tot(wait.total_delay)} to ${tot(best.total_delay)}.`, sub: "Every plan was safety-checked first. Nothing changes until you press the button.", method: best.method };
}
const FLOW = ["Problem", "Trying fixes", "You choose", "Safety-checked"];
function story() {
  const L = S.log, d = lastIdx(L, e => e.event === "disruption"), c = lastIdx(L, e => e.event === "commit"), k = S.kpi, job = S.job, v = verdict();
  let tone = "s-good", step = 0, head, sub = "", btn = null, alt = null;
  if (d < 0) {
    head = `All calm. ${k.on_time_pct}% of ${k.trains} trains are on time.`;
    sub = "Nothing has gone wrong yet. Press the button to cause a problem and watch the twin deal with it.";
    btn = ["Show me: close a busy line", demo];
  } else if (c > d) {
    step = 4; head = "Fixed. The new plan passed the safety check.";
    sub = `${k.on_time_pct}% of trains are on time now.` + (S.playing ? "" : " Press Play to carry on.");
    btn = ["Try another problem", demo];
  } else if (job.status === "running") {
    tone = "s-warn"; step = 2; head = "Trying three ways to fix it\u2026";
    sub = `${job.done.length} of 3 tried. It works on a copy of the railway, so the real plan stays safe. This can take up to two minutes.`;
  } else if (v) {
    tone = "s-warn"; step = 3; head = v.head; sub = v.sub;
    if (v.method) btn = ["Apply this fix", () => commitBest(v.method)];
    alt = ["See all plans", () => go("sched")];
  } else {
    tone = "s-bad"; step = 1; head = `Problem: ${incText(L[d])}.`;
    sub = `${k.late} trains are forecast late. ` + (job.status === "stale" ? "The railway changed while the plans were being worked out, so ask again." : job.status === "failed" ? "The last attempt failed: " + job.error : "Ask the twin for fixes. The clock pauses so you have time to decide.");
    btn = ["Find the best fix", findFix];
  }
  const el = $("story"), sig = JSON.stringify([tone, step, head, sub, btn && btn[0], alt && alt[0]]);
  if (el.dataset.sig === sig) return;
  el.dataset.sig = sig; el.className = "story " + tone;
  el.replaceChildren(
    h("div", { class: "msg" }, h("b", {}, head), h("span", {}, sub)),
    h("div", { class: "flow", "aria-label": "Steps" }, ...FLOW.flatMap((n, i) => [i ? h("em", {}, "\u203a") : null, h("i", { class: i + 1 < step ? "done" : i + 1 === step ? "on" : "" }, `${i + 1} ${n}`)])),
    ...(alt ? [h("button", { class: "alt", onclick: alt[1] }, alt[0])] : []),
    ...(btn ? [h("button", { class: "primary big", onclick: btn[1] }, btn[0])] : []));
}
let resume = false;
async function findFix() {
  resume = S.playing;
  if (S.playing) await act(() => post("/api/clock", { playing: false }));
  await act(() => post("/api/advise"), "Trying three ways to fix it\u2026");
}
async function commitBest(m) {
  const r = await act(() => post("/api/commit/" + m), `"${PLAN[m]}" passed the safety check and is now the plan.`);
  if (r && resume) { resume = false; await act(() => post("/api/clock", { playing: true })); }
  refresh();
}
// A moment when many trains are on the move, so that the demo is worth watching.
function busyMoment() {
  const now = clockNow(), plans = Object.values(S.plan);
  let best = now, most = plans.filter(p => p.visits[0][1] <= now && p.visits.at(-1)[2] > now).length;
  for (let t = now; t < S.scenario.horizon - 7200; t += 1800) {
    const n = plans.filter(p => p.visits[0][1] <= t && p.visits.at(-1)[2] > t).length;
    if (n > most * 1.25 + 3) { best = t; most = n; }
    if (t - now > 43200) break;
  }
  return best;
}
async function demo() {
  const t0 = clockNow();
  if (S.kpi.running < 15) { const t = busyMoment(); if (t > t0 + 60) await act(() => post("/api/clock", { jump_to: Math.round(t) })); await refresh(); }
  const t = clockNow();
  const seg = Object.entries(S.load).sort((a, b) => b[1].trains - a[1].trains || b[1].load - a[1].load).map(x => x[0]).find(id => !(S.closures[id] || []).some(w => w[1] > t)) || S.busiest;
  resume = S.playing;
  if (S.playing) await act(() => post("/api/clock", { playing: false }));
  if (await sendEvent({ type: "close", segment: seg, minutes: 90, note: "signal failure" })) await act(() => post("/api/advise"));
}

// ---------- overview ----------
function overview() {
  const k = S.kpi, p = $("p-overview");
  const busiest = Object.entries(S.load).sort((a, b) => b[1].load - a[1].load).slice(0, 5);
  const lastInc = [...S.log].reverse().find(e => e.event === "disruption");
  p.replaceChildren(
    h("p", { class: "lead" }, `${k.trains} trains are planned. `, h("b", { class: "ok" }, `${k.trains - k.late} will be on time`), k.late ? [", ", h("b", { class: "warn" }, `${k.late} will be late`), k.worst_delay_min > 60 ? [" and the worst is ", h("b", { class: "bad" }, mins(k.worst_delay_min * 60) + " late")] : ""] : "", "."),
    h("div", { class: "cards" },
      card("On time", k.on_time_pct + "%", k.on_time_pct >= 90 ? "ok" : k.on_time_pct >= 75 ? "warn" : "bad"), card("Late trains", k.late, k.late ? "warn" : "ok"),
      card("Worst delay", k.worst_delay_min + " min", k.worst_delay_min > 60 ? "bad" : ""), card("Cancelled", k.cancelled, k.cancelled ? "bad" : "")),
    h("h3", {}, "How many trains, and how late?"), (() => { const d = h("div", { class: "hist" }); hist(d, k.delay_hist); return d; })(),
    h("h3", {}, "Busiest lines in the next 2 hours"),
    h("table", {}, h("tbody", {}, ...busiest.map(([id, v]) => h("tr", { class: "click", title: "Click to choose this line for a problem", onclick: () => pickSeg(id) }, h("td", { class: "l" }, id), h("td", {}, v.trains + " trains"), h("td", { style: "width:90px" }, h("div", { class: "bar" }, h("i", { style: `width:${Math.min(100, v.load)}%;background:${v.load > 85 ? "var(--bad)" : v.load > 60 ? "var(--warn)" : "var(--acc)"}` }))), h("td", {}, v.load + "%"))))),
    h("p", { class: "mut" }, "100% means about 12 trains an hour, which one direction of track carries comfortably."),
    lastInc ? h("div", { class: "note" }, h("b", {}, "Latest problem"), h("br"), `${hm(lastInc.time)} · ${incText(lastInc)}`) : "",
    h("details", { class: "more" }, h("summary", {}, "More detail by type of train"),
      h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, "Type"), h("th", {}, "Trains"), h("th", {}, "Late"), h("th", {}, "Avg delay"))),
        h("tbody", {}, ...Object.entries(k.by_kind).map(([c, v]) => h("tr", {}, h("td", { class: "l" }, h("span", { class: "chip", style: `--c:${COLOR[c] || COLOR.FR}` }, c), " ", KIND[c] || ""), h("td", {}, v.trains), h("td", {}, v.late), h("td", {}, v.avg_delay_min + " min")))))));
}
const card = (l, v, tone = "") => h("div", { class: "card" }, h("small", {}, l), h("b", { class: tone }, v));

// ---------- trains ----------
const tf = { q: "", kind: "", late: false };
function buildTrains() {
  $("p-trains").append(
    h("div", { class: "tcol" },
      h("h3", {}, "All trains"),
      h("div", { class: "row" },
        h("input", { type: "text", placeholder: "Find a train or station", "aria-label": "Find a train", oninput: e => { tf.q = e.target.value.toLowerCase(); trainsTable(); } }),
        h("select", { "aria-label": "Type of train", onchange: e => { tf.kind = e.target.value; trainsTable(); } }, h("option", { value: "" }, "All types"), ...Object.entries(KIND).map(([k, v]) => h("option", { value: k }, v))),
        h("label", { class: "row" }, h("input", { type: "checkbox", onchange: e => { tf.late = e.target.checked; trainsTable(); } }), "late only")),
      h("div", { class: "tlist" }, h("table", { id: "ttab" }, h("thead", {}, h("tr", {}, h("th", {}, "Train"), h("th", { class: "l" }, "Route"), h("th", {}, "Status"), h("th", {}, "Delay"))), h("tbody", {})))),
    h("div", { id: "tdetail" }, h("p", { class: "mut" }, "Pick a train on the left, or click one on the map, to see where it is, when it arrives and why it is late.")));
}
// Where is this train, in words, and when does it reach its next stop?
function status(id) {
  const t = clockNow(), p = S.plan[id], loc = locate(p, t), first = p.visits[0], last = p.visits.at(-1);
  if (!loc) return t < first[1] ? { word: "waiting", text: `Not started. Leaves ${map.node[first[0]]?.name || first[0]} at ${hm(first[2])}.`, pct: 0 } : { word: "done", text: "Arrived at its destination.", pct: 100 };
  const pct = Math.round(100 * (t - first[2]) / Math.max(1, last[1] - first[2]));
  if (loc.node) { const n = map.node[loc.node]; return { word: n.platforms ? "at station" : "passing", text: n.platforms ? `Standing at ${n.name || n.id}.` : `Passing junction ${n.id}.`, pct }; }
  const a = p.visits[loc.i], b = p.visits[loc.i + 1], seg = map.seg[loc.seg], kmh = Math.round(seg.length / 1000 / Math.max(1 / 3600, (b[1] - a[2]) / 3600));
  return { word: "running", text: `Running ${loc.from} \u2192 ${loc.to}, about ${kmh} km/h on this stretch.`, pct };
}
function trainsTable() {
  const rows = Object.entries(S.trains).map(([id, t]) => ({ id, t, late: S.plan[id].visits.at(-1)[1] - t.due, kind: kindOf(id, t), st: status(id).word }))
    .filter(r => (!tf.kind || r.kind === tf.kind) && (!tf.late || r.late > 60) && (!tf.q || r.id.toLowerCase().includes(tf.q) || (r.t.name || "").toLowerCase().includes(tf.q)))
    .sort((a, b) => b.late - a.late || a.id.localeCompare(b.id)).slice(0, 150);
  $("ttab").tBodies[0].replaceChildren(...rows.map(r => h("tr", { class: "click" + (r.id === sel ? " sel" : ""), onclick: () => selectTrain(r.id) },
    h("td", {}, h("span", { class: "chip", style: `--c:${COLOR[r.kind]}` }, r.id)), h("td", { class: "l" }, r.t.name || ""), h("td", { class: "mut" }, r.st), h("td", { class: r.late > 600 ? "bad" : r.late > 60 ? "warn" : "mut" }, r.late > 60 ? mins(r.late) : "on time"))));
}
function trainDetail(d, id) {
  const st = status(id), next = d.rows.find(r => r.station && r.arr > clockNow());
  return [
    h("h3", {}, `${d.id} \u00b7 ${KIND[d.kind] || ""}`),
    h("p", {}, d.name, h("br"), d.delay > 60 ? h("b", { class: "bad" }, `Expected ${mins(d.delay)} late`) : h("b", { class: "ok" }, "On time"), d.rerouted ? h("span", { class: "warn" }, " \u00b7 sent a different way") : ""),
    h("dl", { class: "kv" }, h("dt", {}, "Now"), h("dd", {}, st.text), ...(next ? [h("dt", {}, "Next stop"), h("dd", {}, `${next.node} at ${hm(next.arr)}`, next.delay > 60 ? h("span", { class: "warn" }, ` (${mins(next.delay)} late)`) : " (on time)")] : [])),
    h("div", { class: "progress", title: `${st.pct}% of the journey` }, h("i", { style: `width:${st.pct}%` })),
    d.delay > 60 ? h("div", {}, h("h3", {}, "Why is it late?"), d.chain.length ? h("div", { class: "chain" }, ...d.chain.map(c => h("div", {}, c.text))) : h("p", { class: "mut" }, "It inherited its delay at the start of the journey.")) : "",
    h("h3", {}, "Schedule"),
    h("div", { style: "max-height:260px;overflow:auto" }, h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, "Station"), h("th", {}, "Arrives"), h("th", {}, "Leaves"), h("th", {}, "Late"))),
      h("tbody", {}, ...d.rows.filter(r => r.station).map(r => h("tr", {}, h("td", { class: "l" }, r.node), h("td", {}, hm(r.arr)), h("td", {}, hm(r.dep)), h("td", { class: r.delay > 60 ? "warn" : "mut" }, r.delay > 60 ? mins(r.delay) : "\u2013"))))))];
}
// open: go to the Train Operations screen. Without it the train is shown where you are (the Inspect tab on the map screens).
async function selectTrain(id, open = true) {
  sel = id; map.sel = id; map.dirty = mareyDirty = true; trainsTable();
  if (open) go("trains");
  const d = await act(() => get("/api/train/" + encodeURIComponent(id)));
  if (!d || sel !== id) return;
  detail = d;
  $("tdetail").replaceChildren(...trainDetail(d, id));
  if (!open) $("p-inspect").replaceChildren(...trainDetail(d, id), h("div", { class: "row", style: "margin-top:10px" }, h("button", { onclick: () => go("trains") }, "Open in Train Operations")));
}
// Whatever was clicked on the map or the graph is shown in the Inspect tab.
let inspected = null;
function inspect(p) {
  inspected = p && !p.train && typeof p !== "string" ? p : null;
  if (graphOn) updateGraph();
  const box = $("p-inspect");
  if (screen === "command" || screen === "network") dockTab("inspect");
  if (p && layout.wide) $("dock").classList.add("open"); // with the side panel hidden, the details slide in over the map
  if (!p) { sel = null; map.sel = null; map.dirty = true; box.replaceChildren(h("p", { class: "mut" }, "Click a train, a station or a stretch of track on the map to see it here.")); return; }
  if (typeof p === "string") return selectTrain(p, false);
  if (p.seg) {
    const sg = map.seg[p.seg], l = S.load[p.seg] || {}, closed = (S.closures[p.seg] || []).some(w => w[1] > clockNow());
    box.replaceChildren(
      h("h3", {}, "Track"), h("p", {}, h("b", {}, p.seg), closed ? h("span", { class: "bad" }, " \u00b7 closed") : ""),
      h("dl", { class: "kv" }, h("dt", {}, "Length"), h("dd", {}, `${(sg.length / 1000).toFixed(0)} km`), h("dt", {}, "Type"), h("dd", {}, sg.one_way ? "One direction (part of a double track)" : "Single track, both directions"),
        h("dt", {}, "Next 2 hours"), h("dd", {}, `${l.trains ?? 0} trains, ${l.load ?? 0}% of comfortable capacity`)),
      h("div", { class: "bar", style: "margin:8px 0" }, h("i", { style: `width:${Math.min(100, l.load ?? 0)}%;background:${(l.load ?? 0) > 85 ? "var(--bad)" : (l.load ?? 0) > 60 ? "var(--warn)" : "var(--acc)"}` })),
      h("h3", {}, "Try a problem here"),
      h("div", { class: "row" }, h("button", { class: "primary", onclick: () => sendEvent({ type: "close", segment: p.seg, minutes: 60, note: "closed from the map" }) }, "Close for 1 hour"),
        h("button", { onclick: () => sendEvent({ type: "slow", segments: [p.seg], speed_kmh: 55, note: "speed restriction" }) }, "Slow to 55 km/h"),
        h("button", { onclick: () => pickSeg(p.seg) }, "More options\u2026")));
  } else if (p.node) {
    const n = map.node[p.node], here = Object.keys(S.plan).filter(id => locate(S.plan[id], clockNow())?.node === p.node);
    box.replaceChildren(
      h("h3", {}, n.platforms ? "Station" : "Junction"), h("p", {}, h("b", {}, n.name || n.id), n.name ? ` (${n.id})` : ""),
      h("dl", { class: "kv" }, ...(n.platforms ? [h("dt", {}, "Platforms"), h("dd", {}, `${n.platforms}`), h("dt", {}, "Trains here now"), h("dd", {}, `${here.length}`)] : [h("dt", {}, "What it is"), h("dd", {}, "Trains pass without stopping")])),
      here.length ? h("table", {}, h("tbody", {}, ...here.slice(0, 8).map(id => h("tr", { class: "click", onclick: () => selectTrain(id, false) }, h("td", {}, h("span", { class: "chip", style: `--c:${COLOR[kindOf(id, S.trains[id])]}` }, id)), h("td", { class: "l" }, S.trains[id].name))))) : "",
      ...(n.platforms ? [h("h3", {}, "Try a problem here"), h("div", { class: "row" }, h("button", { class: "primary", onclick: () => sendEvent({ type: "block", station: n.id, platforms: 1, minutes: 60, note: "platform out of use" }) }, "Take a platform out for 1 hour"))] : []));
  }
}
function onPick(p) { inspect(p && p.node ? { node: p.node } : p); }

// ---------- incidents ----------
const PRESETS = [
  { label: "Signal failure on the busiest line", note: "signal failure", ev: () => ({ type: "close", segment: S.busiest, minutes: 30 }) },
  { label: "Overhead wire fault, Kota–Ratlam", note: "overhead wire fault", need: "KOTA-RTM", ev: () => ({ type: "close", segment: "KOTA-RTM", minutes: 60 }) },
  { label: "Flood: Gaya–Dhanbad, 6 hours", note: "flooding on the track", need: "GAYA-DHN", ev: () => ({ type: "close", segment: "GAYA-DHN", minutes: 360 }) },
  { label: "Dense fog over the plains", note: "dense fog", need: "CNB-PRYJ", ev: () => ({ type: "slow", segments: S.segments.filter(s => { const a = map.node[s.a], b = map.node[s.b]; return a.lat >= 24.5 && b.lat >= 24.5 && a.lon >= 76 && b.lon <= 89 && b.lon >= 76; }).map(s => s.id), speed_kmh: 55 }) },
  { label: "Platform out of use at New Delhi", note: "platform out of use", need: "NDLS", ev: () => ({ type: "block", station: "NDLS", platforms: 1, minutes: 120 }) },
];
function buildDisrupt() {
  const p = $("p-disrupt");
  p.append(
    h("h3", {}, "Cause a problem"),
    h("p", { class: "mut" }, "Pick one. It happens at the current time. Then press the button in the bar at the top, or open the Scheduling Lab."),
    h("div", { id: "presets", class: "row" }),
    h("h3", {}, "Or choose your own"),
    h("div", { class: "row" },
      h("select", { id: "kind", "aria-label": "Kind of incident", onchange: disruptTargets }, h("option", { value: "close" }, "Close a segment"), h("option", { value: "slow" }, "Speed restriction (55 km/h)"), h("option", { value: "block" }, "Block a platform"), h("option", { value: "delay" }, "Hold a train")),
      h("select", { id: "target", "aria-label": "Where", style: "min-width:130px" }),
      h("label", { class: "row" }, h("input", { id: "mins", type: "number", min: 1, max: 1440, value: 45, style: "width:70px" }), "min")),
    h("div", { class: "row", style: "margin-top:8px" }, h("button", { class: "primary", onclick: applyCustom }, "Cause it now"), h("button", { onclick: liftAll }, "Lift slow-downs")),
    h("h3", {}, "Random problems"),
    h("p", { class: "mut" }, "Switch on \u201cRandom problems\u201d at the top to let signal failures, breakdowns, fog and floods arrive by themselves. A real system would get these from the control centre."),
    h("div", { class: "row" }, h("label", { class: "row" }, "Intensity", h("select", { id: "intensity", onchange: () => $("live").checked && toggleLive(true) }, h("option", { value: 0.5 }, "calm"), h("option", { value: 1, selected: true }, "normal"), h("option", { value: 3 }, "stormy")))),
    h("h3", {}, "What has happened"), h("ul", { id: "ilog", class: "log" }));
}
function disruptTargets() {
  const box = $("presets"); if (!S) return;
  box.replaceChildren(...PRESETS.filter(x => !x.need || map.node[x.need] || map.seg[x.need]).map(x => h("button", { onclick: () => sendEvent({ ...x.ev(), note: x.note }) }, x.label)));
  const k = $("kind").value, cur = $("target").value;
  const opts = k === "block" ? S.nodes.filter(n => n.platforms).map(n => n.id) : k === "delay" ? Object.keys(S.plan).filter(id => S.plan[id].visits.at(-1)[1] > clockNow() && S.plan[id].visits[0][1] < clockNow()).sort() : S.segments.map(s => s.id);
  $("target").replaceChildren(...opts.map(o => new Option(o === S.busiest && k !== "block" && k !== "delay" ? o + " (busiest)" : o, o)));
  if (opts.includes(cur)) $("target").value = cur; else if (opts.includes(S.busiest)) $("target").value = S.busiest;
}
function applyCustom() {
  const k = $("kind").value, t = $("target").value, m = +$("mins").value;
  const ev = k === "close" ? { type: "close", segment: t, minutes: m } : k === "slow" ? { type: "slow", segments: [t], speed_kmh: 55 } : k === "block" ? { type: "block", station: t, platforms: 1, minutes: m } : { type: "delay", train: t, minutes: m };
  sendEvent(ev);
}
async function sendEvent(ev) {
  const r = await act(() => post("/api/ingest", { events: [ev] }));
  if (!r) return false;
  if (r.ignored.length) { toast(r.ignored[0].error, true); return false; }
  toast("Problem reported."); return true;
}
const liftAll = () => act(() => post("/api/lift", Object.keys(S.limits)), r => `${r.lifted.length} restrictions lifted`);
function incidentLog() {
  const W = { timetable: e => `Timetable created for ${e.trains} trains`, disruption: e => `${e.note || "Incident"}: ${["close", "slow", "block", "delay"].filter(k => e[k] && Object.keys(e[k]).length).map(k => ({ close: "closed", slow: "slowed", block: "platform out at", delay: "held" })[k] + " " + Object.keys(e[k]).slice(0, 3).join(", ") + (Object.keys(e[k]).length > 3 ? "…" : "")).join("; ")} (${e.conflicts} conflicts)`, proposal: e => `Plan "${e.method}": ${mins(e.total_delay)} delay, ${e.violations} unsafe`, commit: e => `Committed "${e.method}"`, rejected: e => `Refused an unsafe plan from "${e.method}"`, lift: e => `Restrictions lifted on ${e.segments.length} segments` };
  $("ilog").replaceChildren(...S.log.slice().reverse().slice(0, 40).map(e => h("li", {}, h("time", {}, `D${day(e.time)} ${hm(e.time)}`), (W[e.event] || (() => e.event))(e))));
}

// ---------- recovery ----------
function buildRecover() {
  $("p-recover").append(
    h("h3", {}, "Ways to fix a problem"),
    h("p", { class: "mut", id: "rhint" }),
    h("div", { class: "row" }, h("button", { id: "advise", class: "primary", onclick: findFix }, "Compare fixes")),
    h("div", { id: "verdict", class: "verdict", hidden: true }),
    h("div", { class: "steps", id: "steps" }),
    h("div", { style: "overflow-x:auto" }, h("table", { id: "props", hidden: true }, h("thead", {}, h("tr", {}, h("th", {}, "Fix"), h("th", { title: "Delay added up over every train" }, "Total delay"), h("th", {}, "Trains late"), h("th", { title: "The independent checker found no possible collision" }, "Safe"), h("th", {}))), h("tbody", {}))),
    h("p", { class: "mut", id: "frozen" }),
    h("h3", {}, "Automation"),
    h("label", { class: "check" }, h("input", { type: "checkbox", id: "auto", onchange: e => act(() => post("/api/flags", { auto_advise: e.target.checked })) }), "Work out fixes automatically after each problem"),
    h("label", { class: "check" }, h("input", { type: "checkbox", id: "pilot", onchange: e => act(() => post("/api/flags", { autopilot: e.target.checked }), e.target.checked ? "Autopilot on: the best safe plan is committed without asking." : "Autopilot off.") }), "Autopilot: apply the best safe fix without asking"),
    h("p", { class: "mut" }, "Off by default. Even with autopilot on, every plan must pass the safety check, and none can change what has already happened."),
    h("h3", {}, "What the three fixes mean"),
    h("div", { class: "note" }, h("b", {}, "Do nothing"), ": trains simply queue in their planned order. Always possible, always safe.", h("br"), h("b", {}, "Send trains round"), ": trains are replanned around each other, using other lines where there are any.", h("br"), h("b", {}, "Smart reorder"), ": a solver changes which train goes first on the same routes, to cut delay. An express counts five times a freight."));
}
function recover() {
  const job = S.job, names = PLAN;
  const disrupted = S.log.some(e => e.event === "disruption");
  $("auto").checked = S.auto_advise; $("pilot").checked = S.autopilot;
  $("rhint").textContent = job.status === "running" ? "Working it out on a copy of the network. The live plan stays safe meanwhile." : job.status === "stale" ? "The railway changed while fixes were being worked out, so they were thrown away. Compare again." : job.status === "failed" ? "Failed: " + job.error : S.proposals.length ? "The green row is the best safe fix. Pressing Use applies it after one more safety check." : disrupted ? "Press Compare fixes. The clock pauses so you have time to decide." : "Nothing to fix yet. Cause a problem first (Simulation Lab).";
  $("advise").disabled = job.status === "running";
  $("steps").replaceChildren(...["wait", "reroute", "optimize"].map(m => h("div", { class: "step " + (job.done.includes(m) ? "done" : job.status === "running" && job.done.length === ["wait", "reroute", "optimize"].indexOf(m) ? "on" : "") }, names[m])));
  const best = [...S.proposals].filter(p => !p.violations).sort((a, b) => a.cost - b.cost)[0];
  $("props").hidden = !S.proposals.length;
  $("props").tBodies[0].replaceChildren(...S.proposals.map(p => h("tr", { class: p === best ? "best" : "" }, h("td", { class: "l" }, names[p.method]), h("td", {}, tot(p.total_delay)), h("td", {}, p.late), h("td", { class: p.violations ? "bad" : "ok" }, p.violations ? `✗ ${p.violations}` : "✓"),
    h("td", {}, h("button", { class: p === best ? "primary" : "", disabled: p.method === "wait" || p.violations > 0, title: p.method === "wait" ? "This is the plan that is already active" : "", onclick: () => commitBest(p.method) }, p.method === "wait" ? "Active" : "Use")))));
  const vd = verdict(); $("verdict").hidden = !vd || job.status === "running"; if (vd) $("verdict").replaceChildren(h("b", {}, vd.head), h("br"), h("span", { class: "mut" }, vd.sub));
  $("frozen").textContent = S.proposals.length ? `These plans leave everything before ${hm(S.proposals[0].frozen)} exactly as it is.` : "";
}

// ---------- AI ----------
function buildAI() {
  const p = $("p-ai");
  p.append(
    h("h3", {}, "Stress test: small delays spreading"),
    h("p", { class: "mut" }, "Delays a few percent of trains by random amounts, many times, and measures how far the knock-on reaches. A snowball factor above 1 means troubles grow as they spread. Exact simulation, not a prediction."),
    h("div", { class: "row" }, h("button", { onclick: runResilience }, "Run stress test")), h("div", { id: "ai-res" }),
    h("h3", {}, "Which closure would hurt most (no recovery)"),
    h("div", { class: "row" }, h("select", { id: "crit-min" }, h("option", { value: 30 }, "30 min"), h("option", { value: 60 }, "60 min"), h("option", { value: 120 }, "2 h")), h("button", { onclick: runCrit }, "Close every busy segment in turn")), h("div", { id: "ai-crit" }),
    h("h3", {}, "Learned model: what a full replan would achieve"),
    h("div", { id: "ai-model" }));
}
function aiStatic() {
  const box = $("ai-model"); if (!info) return;
  if (box.dataset.ready === String(!!info.model) + S.scenario.network) return;
  box.dataset.ready = String(!!info.model) + S.scenario.network;
  if (!info.model) { box.replaceChildren(h("div", { class: "note" }, "No trained model found. Run ", h("code", {}, "python -m aegis train"), " to create one.")); return; }
  const m = info.model;
  box.replaceChildren(
    h("p", { class: "mut" }, "A gradient-boosted model, trained on thousands of simulated closures, that predicts the delay left after the planner has done its best. It answers in milliseconds where the planner takes seconds. It predicts the simulator, not reality, and gives a likely range."),
    h("div", { class: "cards" }, card("Test error", m.mae_minutes + " min"), card("Naive baseline", m.baseline_mae_minutes + " min"), card("Range holds", Math.round(m.interval_coverage_80 * 100) + "%"), card("Trained on", m.samples + " runs")),
    h("p", { class: "mut" }, "Test error is the average miss on closures the model never saw. The naive baseline assumes recovery always removes the same share of delay. The range should hold about 80% of the time."),
    h("div", { class: "row" }, h("select", { id: "est-seg", "aria-label": "Segment" }, ...S.segments.map(s => h("option", { value: s.id, selected: s.id === S.busiest }, s.id))), h("select", { id: "est-min" }, h("option", { value: 30 }, "30 min"), h("option", { value: 60 }, "60 min"), h("option", { value: 120 }, "2 h")), h("button", { onclick: runEstimate }, "Estimate"), h("button", { onclick: runRank }, "Rank all")),
    h("div", { id: "ai-est" }));
}
async function runResilience() {
  $("ai-res").replaceChildren(h("p", { class: "mut" }, "Running…"));
  const r = await act(() => get("/api/ai/resilience")); if (!r) return;
  const m = r.monte_carlo;
  $("ai-res").replaceChildren(
    h("div", { class: "cards" }, card("Typical extra delay", m.weighted_delay_min_p50 + " min"), card("Bad day (1 in 10)", m.weighted_delay_min_p90 + " min"), card("Snowball factor", m.amplification + "×", m.amplification > 1 ? "warn" : "ok"), card("Worst single delay", m.worst_single_delay_min + " min")),
    h("p", { class: "mut" }, "Weighted delay counts an express as five freight trains. Most fragile trains: a 10-minute hold delays the others by…"),
    h("table", {}, h("tbody", {}, ...r.fragile.slice(0, 8).map(f => h("tr", { class: "click", onclick: () => selectTrain(f.train) }, h("td", {}, h("span", { class: "chip", style: `--c:${COLOR[f.kind] || COLOR.FR}` }, f.train)), h("td", {}, f.knock_on_min + " min total"), h("td", {}, f.trains_hit + " trains"), h("td", {}, f.amplification + "×"))))));
}
async function runCrit() {
  $("ai-crit").replaceChildren(h("p", { class: "mut" }, "Running…"));
  const r = await act(() => get("/api/ai/criticality?minutes=" + $("crit-min").value)); if (!r) return;
  $("ai-crit").replaceChildren(h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, "Segment"), h("th", {}, "Conflicts"), h("th", {}, "Late"), h("th", {}, "Delay"))),
    h("tbody", {}, ...r.slice(0, 10).map(c => h("tr", { class: "click", onclick: () => pickSeg(c.segment) }, h("td", { class: "l" }, c.segment), h("td", {}, c.conflicts), h("td", {}, c.late), h("td", {}, c.delay_min + " min"))))));
}
async function runEstimate() {
  $("ai-est").replaceChildren(h("p", { class: "mut" }, "Estimating…"));
  const r = await act(() => get(`/api/ai/estimate?segment=${encodeURIComponent($("est-seg").value)}&minutes=${$("est-min").value}`)); if (!r) return;
  const d = r.recovered_delay_min;
  $("ai-est").replaceChildren(h("div", { class: "cards" }, card("If nobody replans", r.wait_delay_min + " min", "bad"), card("After recovery (likely)", d.p50 + " min", "ok"), card("Range", `${d.p10}–${d.p90} min`), card("Replanning saves", "≈ " + r.saved_min + " min")));
}
async function runRank() {
  $("ai-est").replaceChildren(h("p", { class: "mut" }, "Ranking every busy segment…"));
  const r = await act(() => get("/api/ai/rank?minutes=" + $("est-min").value)); if (!r) return;
  $("ai-est").replaceChildren(h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, "Segment"), h("th", {}, "No replan"), h("th", {}, "After recovery"), h("th", {}, "Range"))),
    h("tbody", {}, ...r.slice(0, 12).map(c => h("tr", { class: "click", onclick: () => pickSeg(c.segment) }, h("td", { class: "l" }, c.segment), h("td", {}, c.wait_delay_min + " min"), h("td", {}, c.recovered_delay_min.p50 + " min"), h("td", { class: "mut" }, `${c.recovered_delay_min.p10}–${c.recovered_delay_min.p90}`))))));
}

// ---------- time-distance chart ----------
let mareyDirty = true, lastMarey = 0;
function buildCorridors() {
  const sel2 = $("corridor"), c = corridors(S), key = Object.keys(c).join("|");
  if (sel2.dataset.k === key) return;
  sel2.dataset.k = key;
  sel2.replaceChildren(...Object.keys(c).map(k => new Option(k, k)));
}

// ---------- tabs and controls ----------
// ---- screens: the shell shows one of six at a time. The map screens share one <main>; the other four are plain sections. ----
let screen = "command", graphOn = false, graph = null;
const MAIN = ["command", "network"];
function dockTab(name) {
  for (const b of document.querySelectorAll("#tabs button")) b.setAttribute("aria-selected", b.dataset.tab === name);
  for (const p of document.querySelectorAll(".dock .panel")) p.hidden = p.id !== "p-" + name;
}
function go(name) {
  screen = name; document.body.dataset.screen = name;
  for (const b of document.querySelectorAll("#screens button")) b.setAttribute("aria-selected", b.dataset.screen === name);
  $("s-main").hidden = !MAIN.includes(name);
  for (const el of document.querySelectorAll(".screen")) el.hidden = el.id !== "s-" + name;
  if (name === "command" && graphOn) showGraph(false);
  $("dock").classList.remove("open");
  if (MAIN.includes(name)) {
    const cur = document.querySelector("#tabs [aria-selected=true]")?.dataset.tab;
    if (name === "network" && cur === "overview") dockTab("inspect");
    if (name === "command" && !cur) dockTab("overview");
    map.dirty = mareyDirty = true; requestAnimationFrame(() => { window.dispatchEvent(new Event("resize")); map.dirty = true; });
    if (name === "network" && !inspected && !sel) inspect(null);
  }
  if (name === "conflicts") loadConflicts();
  if (name === "trains" && S) trainsTable();
  if (name === "network" && graphOn) updateGraph();
  try { history.replaceState(null, "", "#" + name); } catch { /* ignore */ }
}
// Older calls name a tab; each one now belongs to a screen.
function tab(name) {
  if (name === "overview" || name === "learn" || name === "inspect") { if (!MAIN.includes(screen)) go("command"); dockTab(name); }
  else go({ trains: "trains", disrupt: "sim", ai: "sim", recover: "sched" }[name]);
}
function pickSeg(id) {
  go("sim"); $("kind").value = "close"; disruptTargets(); $("target").value = id; toast(`${id} chosen. Set the length and press \u201cCause it now\u201d.`);
}
$("tabs").addEventListener("click", e => { const t = e.target.closest("button")?.dataset.tab; if (t) dockTab(t); });
$("screens").addEventListener("click", e => { const t = e.target.closest("button")?.dataset.screen; if (t) go(t); });

// The network graph (React Flow) is loaded the first time it is asked for.
async function showGraph(on) {
  graphOn = on; $("graph").hidden = !on; $("mapwrap").classList.toggle("graphon", on);
  $("viewMap").setAttribute("aria-pressed", String(!on)); $("viewGraph").setAttribute("aria-pressed", String(on));
  if (!on) { map.dirty = true; return; }
  if (!graph) {
    try {
      document.head.append(h("link", { rel: "stylesheet", href: "/static/vendor/topology.css" }));
      const { mountTopology } = await import("/static/vendor/topology.js");
      graph = mountTopology($("graph"), p => inspect(p));
    } catch (e) { toast("The network graph could not start: " + e.message, true); graphOn = false; $("graph").hidden = true; return; }
  }
  updateGraph();
}
const updateGraph = () => { if (graph && S) graph.update(S, Math.round(clockNow()), inspected); };
// ---- full view ----
const layout = (() => { try { return JSON.parse(localStorage.getItem("aegis.layout") || "{}"); } catch { return {}; } })();
function applyLayout() {
  $("s-main").classList.toggle("wide", !!layout.wide); document.body.classList.toggle("notl", !!layout.notl);
  $("wideBtn").textContent = layout.wide ? "Show side panel" : "Hide side panel"; $("tlBtn").textContent = layout.notl ? "Show timeline" : "Hide timeline";
  if (!layout.wide) $("dock").classList.remove("open");
  sizes(); saveLayout();
}
const saveLayout = () => { try { localStorage.setItem("aegis.layout", JSON.stringify(layout)); } catch { /* ignore */ } };
function sizes() {
  const m = $("s-main"), tl = $("timeline");
  layout.dockW ? m.style.setProperty("--dock-w", layout.dockW + "px") : m.style.removeProperty("--dock-w");
  layout.mareyH ? tl.style.setProperty("--marey-h", layout.mareyH + "px") : tl.style.removeProperty("--marey-h");
  $("splitV").setAttribute("aria-valuenow", String(layout.dockW || Math.round($("dock").getBoundingClientRect().width)));
  $("splitH").setAttribute("aria-valuenow", String(layout.mareyH || 190));
  map.dirty = mareyDirty = true;
}
// Draggable dividers: the side panel's width and the timeline's height. Double-click resets; arrow keys nudge.
const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
function splitter(el, axis) {
  const key = axis === "v" ? "dockW" : "mareyH";
  const set = (x, y) => {
    if (axis === "v") { const r = $("s-main").getBoundingClientRect(); layout.dockW = clamp(Math.round(r.right - x - 4), 280, Math.min(780, Math.round(r.width * 0.7))); }
    else { const tl = $("timeline"), st = document.querySelector(".stage").getBoundingClientRect(), extra = tl.offsetHeight - $("marey").offsetHeight; layout.mareyH = clamp(Math.round(tl.getBoundingClientRect().bottom - y - 4 - extra), 80, Math.round(st.height * 0.65)); }
    sizes();
  };
  let drag = false;
  el.addEventListener("pointerdown", e => { drag = true; try { el.setPointerCapture(e.pointerId); } catch { /* the drag still works while the pointer stays over the page */ } el.classList.add("on"); document.body.classList.add("dragging"); e.preventDefault(); });
  addEventListener("pointermove", e => { if (drag) set(e.clientX, e.clientY); });
  const done = () => { if (!drag) return; drag = false; el.classList.remove("on"); document.body.classList.remove("dragging"); saveLayout(); };
  addEventListener("pointerup", done); addEventListener("pointercancel", done); addEventListener("blur", done);
  el.addEventListener("dblclick", () => { delete layout[key]; sizes(); saveLayout(); });
  el.addEventListener("keydown", e => {
    const grow = axis === "v" ? { ArrowLeft: 24, ArrowRight: -24 } : { ArrowUp: 24, ArrowDown: -24 }, d = grow[e.key];
    if (d == null) { if (e.key === "Home" || e.key === "Escape") { delete layout[key]; sizes(); saveLayout(); } return; }
    e.preventDefault();
    const cur = layout[key] || (axis === "v" ? Math.round($("dock").getBoundingClientRect().width) : 190);
    layout[key] = clamp(cur + d, axis === "v" ? 280 : 80, axis === "v" ? 780 : 600); sizes(); saveLayout();
  });
}
splitter($("splitV"), "v"); splitter($("splitH"), "h");
$("wideBtn").onclick = () => { layout.wide = !layout.wide; applyLayout(); };
$("tlBtn").onclick = () => { layout.notl = !layout.notl; applyLayout(); };
$("dockClose").onclick = () => $("dock").classList.remove("open");
if (document.fullscreenEnabled) {
  $("fsBtn").onclick = () => (document.fullscreenElement ? document.exitFullscreen() : $("s-main").requestFullscreen());
  document.addEventListener("fullscreenchange", () => { $("fsBtn").textContent = document.fullscreenElement ? "Exit full screen" : "Full screen"; map.dirty = true; });
} else $("fsBtn").hidden = true;
$("viewMap").onclick = () => showGraph(false);
$("viewGraph").onclick = () => showGraph(true);

// ---------- Conflict Intelligence ----------
let cfTimer = null;
async function loadConflicts() {
  const box = $("p-conflicts");
  if (!box.firstChild) box.replaceChildren(h("p", { class: "mut" }, "Reading the plan\u2026"));
  const r = await act(() => get("/api/conflicts?hours=6")); if (!r) return;
  const maxR = Math.max(1, ...r.by_reason.map(x => x.minutes)), hrs = n => (n >= 120 ? `${Math.round(n / 60).toLocaleString()} h` : `${n} min`);
  box.replaceChildren(
    h("p", { class: "lead" }, `In the next ${r.window_hours} hours, `, h("b", {}, `${r.trains_held} trains`), " will have to wait for something. Together that is ", h("b", { class: r.wait_minutes > 600 ? "warn" : "" }, hrs(r.wait_minutes)), " of waiting."),
    h("div", { class: "safe-big" + (r.collisions_found ? " bad" : "") },
      h("div", { class: "big" }, r.collisions_found ? `\u2717 ${r.collisions_found}` : "\u2713 0"),
      h("div", {}, h("b", {}, r.collisions_found ? "The checker found ways for trains to collide." : "No two trains can collide in the current plan."), h("br"),
        h("span", { class: "mut" }, r.collisions_found ? r.safety_problems.join(" \u00b7 ") : "An independent checker tested every margin: gaps between trains, junctions, platforms and single track. The planner never produces a plan that fails it; this is what it measured on the one in force now."))),
    h("div", { class: "cards", style: "grid-template-columns:repeat(auto-fit,minmax(170px,1fr))" },
      card("Waits to come", r.waits), card("Trains held", r.trains_held), card("Total waiting", hrs(r.wait_minutes)),
      card("Running with no spare gap", r.tight_pairs + " pairs")),
    h("p", { class: "mut" }, `\u201cNo spare gap\u201d means two trains on the same track are only ${r.headway_seconds} seconds apart, the minimum. A small delay to the first one is passed straight on to the second.`),
    h("div", { class: "twocol", style: "margin:18px 0 0;max-width:none" },
      h("div", {}, h("h3", {}, "Why trains wait"), ...(r.by_reason.length ? r.by_reason.map(x => h("div", { class: "reason" }, h("span", {}, x.label), h("div", { class: "bar" }, h("i", { style: `width:${100 * x.minutes / maxR}%` })), h("span", { class: "mut" }, `${hrs(x.minutes)} \u00b7 ${x.count}\u00d7`))) : [h("p", { class: "mut" }, "Nothing is waiting.")]),
        h("h3", {}, "Where they wait"), h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, "Place"), h("th", {}, "Trains"), h("th", {}, "Waiting"), h("th", { class: "l" }, "Mostly because of"))),
          h("tbody", {}, ...r.hotspots.map(x => h("tr", { class: "click", title: "Show on the map", onclick: () => showPlace(x.place) }, h("td", { class: "l" }, x.place), h("td", {}, x.trains), h("td", {}, hrs(x.minutes)), h("td", { class: "l mut" }, x.main_reason)))))),
      h("div", {}, h("h3", {}, "Longest waits"), h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, "Train"), h("th", { class: "l" }, "Where"), h("th", {}, "Waits"), h("th", { class: "l" }, "For"))),
        h("tbody", {}, ...r.longest.map(x => h("tr", { class: "click", title: x.text, onclick: () => selectTrain(x.train) }, h("td", {}, h("span", { class: "chip", style: `--c:${COLOR[kindOf(x.train, S.trains[x.train])]}` }, x.train)), h("td", { class: "l" }, x.where), h("td", {}, hrs(x.minutes)), h("td", { class: "l mut" }, x.blocker ? `${x.blocker} (${x.reason})` : x.reason))))),
        h("h3", {}, "Tightest stretches"), h("table", {}, h("tbody", {}, ...r.tight_segments.map(x => h("tr", { class: "click", onclick: () => showPlace(x.segment) }, h("td", { class: "l" }, x.segment), h("td", {}, `${x.pairs} pairs at the minimum gap`)))))),
    ),
    h("div", { class: "note", style: "margin-top:18px" }, h("b", {}, "What this does and does not predict."), h("br"), "The planner makes collisions impossible by giving each train its own time on every track, junction and platform, so there are no \u201cpredicted collisions\u201d to show. What it can predict is where a train will be made to wait, and which waits will spread if anything goes wrong. That is what these tables show. Rows are clickable."));
}
function showPlace(id) { go("network"); showGraph(false); inspect(map.seg[id] ? { seg: id } : { node: id }); }
setInterval(() => { if (screen === "conflicts" && S?.playing) loadConflicts(); }, 15000);

$("play").onclick = () => act(() => post("/api/clock", { playing: !S.playing, speed: +$("speed").value }));
$("speed").onchange = () => act(() => post("/api/clock", { speed: +$("speed").value }));
const toggleLive = on => act(() => post("/api/live", { enabled: on, intensity: +($("intensity")?.value || 1) }), on ? "Live feed on: incidents will arrive at random." : "Live feed off.");
$("live").onchange = e => toggleLive(e.target.checked);
const mapOpts = () => { map.opts = { load: $("lyLoad").checked, trails: $("lyTrails").checked, labels: $("lyLabels").checked, mode: $("colorMode").value }; map.dirty = true; };
for (const id of ["lyLoad", "lyTrails", "lyLabels", "colorMode"]) $(id).onchange = () => { mapOpts(); legend(); };
$("tourbtn").onclick = startTour;
$("fit").onclick = () => map.fit();
$("scrub").oninput = e => { view = +e.target.value; map.dirty = mareyDirty = true; };
$("tonow").onclick = () => { view = null; map.dirty = mareyDirty = true; };
$("jump").onclick = async () => { const t = Math.round(view); view = null; await act(() => post("/api/clock", { jump_to: t }), "The twin clock moved forward."); refresh(); };
$("corridor").onchange = $("window").onchange = () => (mareyDirty = true);
$("marey").addEventListener("click", e => {
  if (!mareyGeo) return;
  const r = $("marey").getBoundingClientRect(), x = e.clientX - r.left, y = e.clientY - r.top; let best = null, bd = 8;
  for (const { id, pts } of mareyGeo.lines) for (let i = 1; i < pts.length; i++) {
    const a = pts[i - 1], b = pts[i]; if (!a || !b) continue;
    const dx = b[0] - a[0], dy = b[1] - a[1], l2 = dx * dx + dy * dy || 1, f = Math.max(0, Math.min(1, ((x - a[0]) * dx + (y - a[1]) * dy) / l2)), d = Math.hypot(x - a[0] - f * dx, y - a[1] - f * dy);
    if (d < bd) { bd = d; best = id; }
  }
  if (best) inspect(best);
});

// ---------- the frame loop ----------
function frame(ts) {
  requestAnimationFrame(frame);
  if (!S) return;
  const t = viewT();
  const onMap = MAIN.includes(screen);
  if (onMap && (S.playing || map.dirty)) { map.t = t; map.draw(); }
  if (graphOn && S.playing && ts - (frame.g || 0) > 1000) { frame.g = ts; updateGraph(); }
  $("clock").textContent = hm(t); $("day").textContent = `day ${day(t)}` + (view != null ? " · preview" : "");
  $("clock").style.color = view != null ? "var(--warn)" : "";
  if (view == null) $("scrub").value = t;
  const away = view != null && Math.abs(view - clockNow()) > 60;
  $("previewbar").hidden = !away;
  if (away) $("previewtxt").textContent = `Previewing the plan at ${hm(view)} (day ${day(view)}). The twin clock is at ${hm(clockNow())}.`;
  if (screen === "command" && (mareyDirty || S.playing) && ts - lastMarey > 400) {
    lastMarey = ts; mareyDirty = false;
    const c = corridors(S)[$("corridor").value]; if (c) mareyGeo = drawMarey($("marey"), S, c, t, +$("window").value, sel);
  }
}

// ---------- start ----------
applyLayout();
buildTrains(); buildDisrupt(); buildRecover(); buildAI();
$("p-inspect").append(h("p", { class: "mut" }, "Click a train, a station or a stretch of track on the map to see it here."));
$("p-learn").append(learn());
(async () => {
  try { info = await get("/api/info"); } catch { /* the state request below reports the problem */ }
  await refresh();
  if (S) {
    requestAnimationFrame(frame);
    const first = location.hash.slice(1); if (["network", "trains", "conflicts", "sched", "sim"].includes(first)) go(first);
    if (firstVisit()) setTimeout(startTour, 600);
  }
})();
