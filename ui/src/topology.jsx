// The network as a graph: stations are nodes, track is edges. You can drag stations around, and click a link or station to act on it.
// It is a view of the railway, not an editor of it: the planner's network is fixed for a scenario, so moving a node only changes the picture.
import "@xyflow/react/dist/style.css";
import { createRoot } from "react-dom/client";
import { useEffect, useMemo, useState } from "react";
import { Background, Controls, Handle, MiniMap, Panel, Position, ReactFlow, useNodesState } from "@xyflow/react";

const active = (wins, t) => (wins || []).some(w => w[0] <= t && t < w[1]);
const heat = l => (l > 85 ? "#f08a3e" : l > 60 ? "#e0b341" : l > 30 ? "#3dbb9a" : "#4b6a80");

function Station({ data }) {
  const cls = "tp-node" + (data.major ? " major" : "") + (data.junction ? " junction" : "") + (data.lost ? " lost" : "") + (data.selected ? " selected" : "");
  return (
    <div className={cls} title={data.name}>
      <Handle type="target" position={Position.Top} className="tp-h" />
      <Handle type="source" position={Position.Top} className="tp-h" />
      {data.junction ? "" : <b>{data.id}</b>}
      {data.platforms ? <small>{data.platforms}p</small> : null}
    </div>
  );
}
const nodeTypes = { station: Station };

function layoutFor(S) {
  const geo = S.scenario.geo;
  const xs = S.nodes.map(n => (geo ? (n.lon - 68) * 30 : n.x * 0.6)), ys = S.nodes.map(n => (geo ? (38 - n.lat) * 36 : n.y * 0.6));
  const key = "aegis.topology." + S.scenario.label;
  let saved = {}; try { saved = JSON.parse(localStorage.getItem(key) || "{}"); } catch { /* ignore */ }
  return { key, nodes: S.nodes.map((n, i) => ({ id: n.id, type: "station", position: saved[n.id] || { x: xs[i], y: ys[i] }, data: { id: n.id, name: n.name || n.id, major: n.major, platforms: n.platforms, junction: !n.platforms } })) };
}

function Topology({ S, t, sel, onPick }) {
  const layout = useMemo(() => layoutFor(S), [S.scenario.label, S.nodes.length]);
  const [nodes, setNodes, onNodesChange] = useNodesState(layout.nodes);
  useEffect(() => setNodes(layout.nodes), [layout]);
  const shown = useMemo(() => nodes.map(n => ({ ...n, data: { ...n.data, lost: (S.blocked[n.id] || []).some(w => w[0] <= t && t < w[1]), selected: sel && sel.node === n.id } })), [nodes, S, t, sel]);
  const edges = useMemo(() => {
    const groups = new Map();
    for (const s of S.segments) { const k = [s.a, s.b].sort().join("|"); if (!groups.has(k)) groups.set(k, []); groups.get(k).push(s); }
    return [...groups.values()].map(list => {
      const s = list[0], closed = list.some(x => active(S.closures[x.id], t)), slow = !closed && list.some(x => S.limits[x.id] != null && t >= S.now);
      const load = Math.max(...list.map(x => S.load[x.id]?.load ?? 0)), trains = list.reduce((a, x) => a + (S.load[x.id]?.trains ?? 0), 0);
      const top = list.reduce((a, x) => ((S.load[x.id]?.load ?? 0) >= (S.load[a.id]?.load ?? 0) ? x : a), s);
      const isSel = sel && sel.seg && list.some(x => x.id === sel.seg);
      return { id: s.id, source: s.a, target: s.b, type: "straight", animated: closed, selected: isSel, interactionWidth: 18,
        label: closed ? "closed" : slow ? "slow" : load >= 60 ? load + "%" : undefined, labelStyle: { fill: "#e2edf5", fontSize: 11 }, labelBgStyle: { fill: "#0f1820" },
        data: { ids: list.map(x => x.id), top: top.id },
        style: { stroke: closed ? "#ff5d5d" : slow ? "#f2b441" : heat(load), strokeWidth: (isSel ? 3 : 0) + 1.5 + Math.min(4, trains / 3), strokeDasharray: closed ? "6 5" : undefined } };
    });
  }, [S, t, sel]);
  const save = () => { try { localStorage.setItem(layout.key, JSON.stringify(Object.fromEntries(nodes.map(n => [n.id, n.position])))); } catch { /* ignore */ } };
  return (
    <ReactFlow nodes={shown} edges={edges} nodeTypes={nodeTypes} onNodesChange={onNodesChange} colorMode="dark" fitView fitViewOptions={{ padding: 0.1 }} onInit={inst => { for (const ms of [60, 400]) setTimeout(() => inst.fitView({ padding: 0.1 }), ms); }} minZoom={0.3} maxZoom={3} proOptions={{ hideAttribution: true }}
      nodesConnectable={false} edgesFocusable={false} onNodeDragStop={save}
      onNodeClick={(_, n) => onPick({ node: n.id })} onEdgeClick={(_, e) => onPick({ seg: e.data.top, ids: e.data.ids })} onPaneClick={() => onPick(null)}>
      <Background gap={28} color="#16242f" />
      <Controls showInteractive={false} />
      <MiniMap pannable zoomable nodeColor="#4b6a80" maskColor="#0a101699" style={{ background: "#0f1820" }} />
      <Panel position="top-left"><div className="tp-help">Drag stations to arrange them. Click a link or a station to inspect it. Thick lines carry more trains; orange is packed, red dashed is closed.
        <button onClick={() => { try { localStorage.removeItem(layout.key); } catch { /* ignore */ } setNodes(layout.nodes.map(n => ({ ...n }))); }}>Reset layout</button></div></Panel>
    </ReactFlow>
  );
}

export function mountTopology(el, onPick) {
  const root = createRoot(el);
  let last = null;
  const api = {
    update(S, t, sel) { last = { S, t, sel }; root.render(<Topology S={S} t={t} sel={sel} onPick={onPick} />); },
    destroy() { root.unmount(); },
    get ready() { return !!last; },
  };
  return api;
}
