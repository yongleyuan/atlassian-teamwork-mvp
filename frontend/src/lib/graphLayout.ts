/** Deterministic radial layout for the Graph Explorer (unit-tested). */
import { type Edge, MarkerType, type Node } from "@xyflow/react";

import type { GraphData, NodeView } from "./types";

const COLORS: Record<string, string> = {
  Project: "#ffd5d2", WorkItem: "#cce0ff", Document: "#baf3db", Meeting: "#dfd8fd", Person: "#fedec8",
};

/** Radial layout: root in the centre, neighbours by type on rings. Deterministic, no layout library. */
export function layout(data: GraphData): { nodes: Node[]; edges: Edge[] } {
  const others = data.nodes.filter((n) => n.id !== data.root);
  const direct = new Set(data.edges.flatMap((e) => (e.from === data.root ? [e.to] : e.to === data.root ? [e.from] : [])));
  const ring1 = others.filter((n) => direct.has(n.id)).sort((a, b) => a.entity_type.localeCompare(b.entity_type));
  const ring2 = others.filter((n) => !direct.has(n.id)).sort((a, b) => a.entity_type.localeCompare(b.entity_type));
  const pos = new Map<string, { x: number; y: number }>([[data.root, { x: 0, y: 0 }]]);
  const place = (list: NodeView[], radius: number) =>
    list.forEach((n, i) => {
      const a = (2 * Math.PI * i) / Math.max(list.length, 1);
      pos.set(n.id, { x: Math.cos(a) * radius, y: Math.sin(a) * radius });
    });
  place(ring1, 320);
  place(ring2, 620);
  const nodes: Node[] = data.nodes.map((n) => ({
    id: n.id,
    position: pos.get(n.id) ?? { x: 0, y: 0 },
    data: { label: `${n.key && !n.title.includes(n.key) ? n.key + " · " : ""}${n.title}`, entity: n },
    style: {
      background: COLORS[n.entity_type] ?? "#eee", border: n.id === data.root ? "2px solid #0c66e4" : "1px solid #c1c7d0",
      borderRadius: 8, fontSize: 12, width: 190, padding: 6,
    },
  }));
  const edges: Edge[] = data.edges.map((e) => ({
    id: e.id, source: e.from, target: e.to, label: e.relation_type.replace("_", " ").toLowerCase(),
    labelStyle: { fontSize: 10, fill: "#5e6c84" }, markerEnd: { type: MarkerType.ArrowClosed },
    style: e.rule === "mention_scan" ? { strokeDasharray: "4 3" } : undefined,
  }));
  return { nodes, edges };
}

