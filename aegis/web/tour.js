// A one-minute guided tour: dims the page, lights up one part at a time and says what it is in plain words.
import { h } from "./util.js";

const STEPS = [
  { at: "#story", title: "Start here", text: "This bar says what is happening in plain words and offers the one thing worth doing next. The four steps on it are the whole idea: a problem happens, the twin tries fixes, you choose, a safety check approves." },
  { at: "#screens", title: "Six screens", text: "Command Centre is the overview. Network Twin is the map and a graph of the network. Train Operations looks at one train at a time. Conflict Intelligence shows where trains are held up. Scheduling Lab compares ways to re-plan. Simulation Lab is where you break things on purpose." },
  { at: "#mapwrap", title: "The map", text: "Each dot is a train. Green is on time, amber is a little late, red is very late. Grey and green lines are quiet track, orange is packed, a red dashed line is closed. Scroll to zoom, drag to move, click any train." },
  { at: ".ctl", title: "Time", text: "This is a simulation, so time is yours to control. Press Play to run it, pick how fast, or let random problems arrive on their own." },
  { at: "#timeline", title: "The train timeline", text: "The same trains drawn as lines: time goes across, the route goes down. A steep line is a train moving. A flat stretch is a train waiting. Lots of flat lines together is a jam. Drag the slider to look at another time." },
  { at: "#tabs", title: "The side panel", text: "Summary: how the whole network is doing. Inspect: whatever you click on the map, with buttons to try a problem there. Learn: what every word means." },
  { at: "#safety", title: "Why you can trust a plan", text: "No plan is used unless a separate checker, written independently of the planner, agrees that no two trains can collide. If a plan fails, it is thrown away and you are told." },
  { at: "#story", title: "Now try it", text: "Press the button on the bar. It closes a busy line, works out three ways to fix it, and shows you which is best. Then you decide. That is all the twin does: notice, predict, suggest, verify, explain." },
];

let i = 0, onkey = null;
const $ = s => document.querySelector(s);

function place() {
  const st = STEPS[i], el = $(st.at), root = $("#tour"), spot = root.querySelector(".spot"), card = root.querySelector(".tourcard");
  const r = el.getBoundingClientRect(), pad = 6, vw = innerWidth, vh = innerHeight;
  Object.assign(spot.style, { left: r.left - pad + "px", top: r.top - pad + "px", width: r.width + pad * 2 + "px", height: r.height + pad * 2 + "px" });
  card.replaceChildren(
    h("div", { class: "tourstep" }, `${i + 1} of ${STEPS.length}`),
    h("h3", { id: "tourh" }, st.title), h("p", {}, st.text),
    h("div", { class: "row tourbtns" },
      h("button", { onclick: close }, "Skip"),
      h("span", { style: "flex:1" }),
      i > 0 ? h("button", { onclick: () => go(i - 1) }, "Back") : null,
      h("button", { class: "primary", onclick: () => (i === STEPS.length - 1 ? close() : go(i + 1)) }, i === STEPS.length - 1 ? "Done" : "Next")));
  const cw = Math.min(340, vw - 24); card.style.width = cw + "px";
  const ch = card.offsetHeight;
  let x = Math.min(Math.max(12, r.left), vw - cw - 12), y = r.bottom + 14;
  if (y + ch > vh - 12) y = r.top - ch - 14;           // no room below: above
  if (y < 12) { y = Math.max(12, vh - ch - 16); x = r.left > vw / 2 ? 16 : vw - cw - 16; } // a big target: park the card in a corner
  card.style.left = x + "px"; card.style.top = y + "px";
  card.querySelector(".primary").focus();
}
function go(n) { i = n; place(); }
function close() {
  $("#tour").hidden = true; removeEventListener("keydown", onkey); removeEventListener("resize", place);
  try { localStorage.setItem("aegis.tour", "done"); } catch { /* private mode: the tour just shows again */ }
}
export function startTour() {
  i = 0; $("#tour").hidden = false;
  onkey = e => { if (e.key === "Escape") close(); else if (e.key === "ArrowRight" && i < STEPS.length - 1) go(i + 1); else if (e.key === "ArrowLeft" && i > 0) go(i - 1); };
  addEventListener("keydown", onkey); addEventListener("resize", place); place();
}
export function firstVisit() { try { return !localStorage.getItem("aegis.tour"); } catch { return false; } }
