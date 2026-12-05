import { describe, expect, it } from "vitest";

import { formatBytes, formatDuration, parseAnswer, spanTree } from "@/lib/format";
import { layout } from "@/lib/graphLayout";
import type { GraphData, SpanView } from "@/lib/types";

describe("parseAnswer", () => {
  it("splits text and citation markers", () => {
    expect(parseAnswer("Blocked by Legal [S2][S1]. Done.")).toEqual([
      { kind: "text", text: "Blocked by Legal " },
      { kind: "cite", id: "S2" },
      { kind: "cite", id: "S1" },
      { kind: "text", text: ". Done." },
    ]);
  });
  it("handles answers without citations", () => {
    expect(parseAnswer("plain")).toEqual([{ kind: "text", text: "plain" }]);
    expect(parseAnswer("")).toEqual([]);
  });
});

describe("formatting", () => {
  it("formats durations", () => {
    expect(formatDuration(0.2)).toBe("<1 ms");
    expect(formatDuration(42.4)).toBe("42 ms");
    expect(formatDuration(1530)).toBe("1.53 s");
    expect(formatDuration(null)).toBe("–");
  });
  it("formats bytes", () => {
    expect(formatBytes(500)).toBe("500 B");
    expect(formatBytes(2048)).toBe("2.0 KB");
    expect(formatBytes(3 * 1024 * 1024)).toBe("3.0 MB");
  });
});

const span = (id: string, parent: string | null, offset: number): SpanView => ({
  span_id: id, parent_span_id: parent, name: id, status: "ok", error: "", started_at: "", offset_ms: offset,
  duration_ms: 1, attributes: {}, events: [],
});

describe("spanTree", () => {
  it("orders depth-first by offset with depths", () => {
    const rows = spanTree([span("c", "a", 5), span("a", null, 0), span("b", "a", 1), span("d", "b", 2)]);
    expect(rows.map((r) => [r.span_id, r.depth])).toEqual([["a", 0], ["b", 1], ["d", 2], ["c", 1]]);
  });
  it("treats spans with unknown parents as roots", () => {
    expect(spanTree([span("x", "missing", 0)])[0].depth).toBe(0);
  });
});

describe("graph layout", () => {
  const node = (id: string, type = "WorkItem") => ({
    id, entity_type: type as never, title: id, key: null, status: null, source_url: "", source_type: null,
    source_name: null, is_synthetic: false,
  });
  const data: GraphData = {
    root: "r",
    truncated: false,
    nodes: [node("r", "Project"), node("a"), node("b"), node("far")],
    edges: [
      { id: "e1", from: "a", to: "r", relation_type: "BELONGS_TO", rule: "structural" },
      { id: "e2", from: "b", to: "r", relation_type: "BELONGS_TO", rule: "structural" },
      { id: "e3", from: "far", to: "a", relation_type: "MENTIONS", rule: "mention_scan" },
    ],
  };
  it("puts root at the centre, direct neighbours on the inner ring", () => {
    const { nodes, edges } = layout(data);
    const pos = Object.fromEntries(nodes.map((n) => [n.id, Math.hypot(n.position.x, n.position.y)]));
    expect(pos.r).toBe(0);
    expect(Math.round(pos.a)).toBe(320);
    expect(Math.round(pos.far)).toBe(620);
    expect(edges.find((e) => e.id === "e3")?.style).toEqual({ strokeDasharray: "4 3" });
  });
});
