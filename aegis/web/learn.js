// The Learn tab: the same story as the tour, a little slower, with the words explained.
import { h } from "./util.js";
import { startTour } from "./tour.js";

const sections = [
  ["The idea in one minute", [
    "A railway runs on a timetable, and things go wrong: a signal fails, fog slows everything, a platform is out of use. One late train makes the ones behind it late, and so on. A digital twin is a live copy of the railway in software, so that you can ask \u201cwhat happens if\u2026\u201d and \u201cwhat is the best fix?\u201d without touching the real one.",
    "This twin does five things: it notices a problem, predicts what it will cost, tries different fixes, checks that each fix is safe, and explains why a train is late. A person always makes the final decision.",
  ]],
  ["Ten minutes, step by step", [
    ["1. Press the green button", "Under the title bar, the bar says \u201cAll calm\u201d. Press \u201cShow me\u201d. A busy line closes. Watch the dots on the map turn amber and red."],
    ["2. Wait for the fixes", "The twin tries three ways to repair the problem on a copy of the railway. This takes a few seconds."],
    ["3. Read the verdict", "The bar says which fix is best and how much delay it saves. Open the Scheduling Lab to see all three side by side."],
    ["4. Apply it", "Press \u201cApply this fix\u201d. It is checked once more for safety and then becomes the plan. The map recovers."],
    ["5. Ask why", "Open Train Operations (or click a train on the map), pick a late one and read \u201cWhy is it late?\u201d. It follows the chain back to the cause."],
    ["6. Try the Simulation Lab and Conflict Intelligence", "Run the stress test to see how fragile the timetable is and rank which closures would hurt most. Conflict Intelligence shows where trains are made to wait and why."],
  ]],
  ["How to read the screen", [
    ["Dots on the map", "Trains. Green is on time, amber up to 30 minutes late, red more than 30. You can switch to colouring by type of train."],
    ["Network graph", "On the Network Twin screen, switch to \u201cNetwork graph\u201d to see the railway as stations joined by links. Drag stations to arrange them (this only changes the picture), thick links carry more trains, and clicking a link or station lets you try a problem there."],
    ["Lines on the map", "Quiet track is grey-green. Orange means packed. Red dashed means closed. Yellow means slow-down. Scroll to zoom, drag to move."],
    ["Train timeline", "Time goes across, the route goes down. A steep line is a train moving; a flat stretch is a train waiting. Many flat lines together is a jam. Red bands are closures."],
    ["Making room", "Drag the thin bars between the map, the timeline and the side panel to resize them (double-click a bar to reset it, or focus it and use the arrow keys). The buttons at the top right of the map hide the timeline, hide the side panel, or fill the whole screen."],
    ["The slider", "Drag it to see the plan at another time. The real clock only moves if you choose \u201cMove the twin clock here\u201d."],
  ]],
  ["Words you will meet", [
    ["Safety check", "A second program, written separately from the planner, checks that no two trains can be too close. A plan that fails is thrown away."],
    ["Single track", "One track used in both directions, so trains must wait for each other at stations."],
    ["Headway", "The minimum gap between two trains one behind the other. Here, two minutes."],
    ["Priority", "An express or Rajdhani counts five times a freight train when plans are compared, because more people are waiting."],
    ["Snowball factor", "In the stress test: above 1\u00d7 means a small delay grows as it spreads."],
    ["Clock paused", "Fixes are worked out for \u201cfrom now on\u201d. If time runs on while you decide, they go out of date, so the twin pauses the clock when you ask for fixes."],
  ]],
  ["What this is not", [
    "It is not connected to any real railway and its timetable is generated, not real. Distances and stations are approximate. Signals, gradients, crews and energy are not modelled. It is research software and must not be used to control trains.",
  ]],
];

export function learn() {
  const root = h("div", { class: "learn" });
  root.append(h("div", { class: "row" }, h("button", { class: "primary", onclick: startTour }, "Take the 1-minute tour")));
  for (const [title, body] of sections) {
    root.append(h("h4", {}, title));
    const items = body.map(b => Array.isArray(b) ? h("li", {}, h("b", {}, b[0] + ": "), b[1]) : h("p", {}, b));
    if (items[0].tagName === "LI") root.append(h("ul", {}, ...items)); else root.append(...items);
  }
  root.append(h("p", { class: "mut", style: "margin-top:14px" }, "Full walkthrough with the code: docs/LEARN.md in the project."));
  return root;
}
