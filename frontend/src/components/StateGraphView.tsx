"use client";

import { useEffect, useRef, useState } from "react";
import { ArrowRight, GitBranch, Lock, Plus, Radio, RotateCcw, Trash2 } from "lucide-react";
import { cn, count, relationWords } from "@/lib/utils";
import type { NodeEdge, WorkNodeSummary } from "@/lib/types";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";

const VIEWBOX_W = 1040;

function computeDefaultPositions(
  nodes: WorkNodeSummary[]
): Record<string, { x: number; y: number }> {
  const out: Record<string, { x: number; y: number }> = {};
  if (nodes.length === 1) {
    out[nodes[0].id] = { x: 520, y: 205 };
    return out;
  }
  if (nodes.length === 2) {
    out[nodes[0].id] = { x: 300, y: 205 };
    out[nodes[1].id] = { x: 740, y: 205 };
    return out;
  }
  if (nodes.length === 3) {
    out[nodes[0].id] = { x: 520, y: 108 };
    out[nodes[1].id] = { x: 225, y: 318 };
    out[nodes[2].id] = { x: 815, y: 318 };
    return out;
  }
  nodes.forEach((n, idx) => {
    const col = idx % 3;
    const row = Math.floor(idx / 3);
    out[n.id] = {
      // 100 between cards: an edge label is 80 wide and must fit in the gap.
      x: 145 + col * 350 + (row % 2 === 1 ? 50 : 0),
      y: 112 + row * 205,
    };
  });
  return out;
}

export function StateGraphView({
  nodes,
  edges,
  onSelectNode,
  onCreateEdge,
  onDeleteEdge,
}: {
  nodes: WorkNodeSummary[];
  edges: NodeEdge[];
  onSelectNode: (nodeId: string) => void;
  onCreateEdge: (
    sourceId: string,
    targetId: string,
    relationType: NodeEdge["relation_type"]
  ) => Promise<void>;
  onDeleteEdge: (nodeId: string, edgeId: string) => Promise<void>;
}) {
  const [linking, setLinking] = useState(false);
  const [srcId, setSrcId] = useState(nodes[0]?.id || "");
  const [tgtId, setTgtId] = useState(nodes[1]?.id || nodes[0]?.id || "");
  const [relType, setRelType] = useState<NodeEdge["relation_type"]>("depends_on");
  const [positions, setPositions] = useState<Record<string, { x: number; y: number }>>(
    () => computeDefaultPositions(nodes)
  );

  const svgRef = useRef<SVGSVGElement>(null);
  const dragRef = useRef<{
    id: string;
    startClientX: number;
    startClientY: number;
    origX: number;
    origY: number;
    moved: boolean;
  } | null>(null);

  const viewHeight =
    nodes.length <= 3
      ? 435
      : Math.max(435, Math.ceil(nodes.length / 3) * 215 + 70);

  useEffect(() => {
    setPositions((prev) => {
      const defaults = computeDefaultPositions(nodes);
      const next: Record<string, { x: number; y: number }> = {};
      for (const n of nodes) {
        next[n.id] = prev[n.id] || defaults[n.id];
      }
      return next;
    });
  }, [nodes]);

  const nodeMap = new Map(nodes.map((n) => [n.id, n]));

  // An edge label is 80x20 and a card 250x112, both centred on their position.
  const coversACard = (x: number, y: number) =>
    nodes.some((n) => {
      const pos = positions[n.id];
      return pos && Math.abs(pos.x - x) < 165 && Math.abs(pos.y - y) < 66;
    });

  const edgeShapes = edges.flatMap((edge, idx) => {
    const from = positions[edge.source_node_id];
    const to = positions[edge.target_node_id];
    if (!from || !to) return [];

    const dx = to.x - from.x;
    const dy = to.y - from.y;
    const len = Math.max(1, Math.hypot(dx, dy));
    const side = idx % 2 === 0 ? 1 : -1;
    // A slight bend; a wide one when the label would otherwise sit on a card in between.
    const bends = [30, -30, 160, -160].map((bend) => {
      const cx = (from.x + to.x) / 2 - (dy / len) * bend * side;
      const cy = (from.y + to.y) / 2 + (dx / len) * bend * side;
      // Quadratic Bezier midpoint at t=0.5
      return {
        cx,
        cy,
        labelX: (from.x + 2 * cx + to.x) / 4,
        labelY: (from.y + 2 * cy + to.y) / 4,
      };
    });
    const { cx, cy, labelX, labelY } =
      bends.find((b) => b.labelY > 12 && !coversACard(b.labelX, b.labelY)) ?? bends[0];

    const color =
      edge.relation_type === "blocks"
        ? "#f43f5e"
        : edge.relation_type === "depends_on"
        ? "#f59e0b"
        : "#818cf8";
    const d = `M ${from.x} ${from.y} Q ${cx} ${cy} ${to.x} ${to.y}`;
    return [{ edge, color, d, labelX, labelY }];
  });

  const handleLinkSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!srcId || !tgtId || srcId === tgtId) return;
    await onCreateEdge(srcId, tgtId, relType);
    setLinking(false);
  };

  const handlePointerMove = (e: React.PointerEvent<SVGSVGElement>) => {
    const drag = dragRef.current;
    const svg = svgRef.current;
    if (!drag || !svg) return;
    const rect = svg.getBoundingClientRect();
    if (rect.width === 0 || rect.height === 0) return;

    const dxPx = e.clientX - drag.startClientX;
    const dyPx = e.clientY - drag.startClientY;
    if (Math.hypot(dxPx, dyPx) > 4) {
      drag.moved = true;
    }

    const scaleX = VIEWBOX_W / rect.width;
    const scaleY = viewHeight / rect.height;
    const nextX = Math.max(135, Math.min(VIEWBOX_W - 135, drag.origX + dxPx * scaleX));
    const nextY = Math.max(68, Math.min(viewHeight - 68, drag.origY + dyPx * scaleY));

    setPositions((prev) => ({
      ...prev,
      [drag.id]: { x: nextX, y: nextY },
    }));
  };

  const handlePointerUp = () => {
    dragRef.current = null;
  };

  return (
    <div className="flex h-full flex-col overflow-y-auto px-4 py-4 sm:px-8 sm:py-6 space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-base font-semibold tracking-tight text-zinc-950 dark:text-zinc-50 flex items-center gap-2">
            <GitBranch className="h-4 w-4 text-brand-400" />
            How your projects connect
          </h2>
          <p className="mt-0.5 text-xs text-zinc-500 dark:text-zinc-400">
            {count(nodes.length, "project")}, {count(edges.length, "link")}. Click one to open it, drag to rearrange.
          </p>
        </div>

        <div className="flex items-center gap-2">
          <Button
            size="sm"
            variant="ghost"
            onClick={() => setPositions(computeDefaultPositions(nodes))}
            title="Put the cards back"
          >
            <RotateCcw className="h-3.5 w-3.5" /> Reset layout
          </Button>
          {nodes.length >= 2 && (
            <Button
              size="sm"
              variant="secondary"
              onClick={() => {
                setSrcId(nodes[0]?.id || "");
                setTgtId(nodes[1]?.id || "");
                setLinking(!linking);
              }}
            >
              <Plus className="h-3.5 w-3.5" /> Link two projects
            </Button>
          )}
        </div>
      </div>

      {linking && (
        <form
          onSubmit={handleLinkSubmit}
          className="flex flex-wrap items-center gap-2 rounded-xl border border-zinc-200/80 dark:border-white/[0.08] bg-zinc-50/60 dark:bg-white/[0.025] p-3.5 text-xs"
        >
          <select
            value={srcId}
            onChange={(e) => setSrcId(e.target.value)}
            className="rounded-lg border border-zinc-200/80 dark:border-white/[0.08] bg-surface-1 px-2.5 py-1.5 text-zinc-900 dark:text-zinc-100"
          >
            {nodes.map((n) => (
              <option key={n.id} value={n.id}>
                {n.title}
              </option>
            ))}
          </select>
          <select
            value={relType}
            onChange={(e) =>
              setRelType(e.target.value as NodeEdge["relation_type"])
            }
            className="rounded-lg border border-zinc-200/80 dark:border-white/[0.08] bg-surface-1 px-2.5 py-1.5 font-mono text-zinc-900 dark:text-zinc-100"
          >
            <option value="blocks">blocks</option>
            <option value="depends_on">depends on</option>
            <option value="informs">informs</option>
            <option value="relates_to">is related to</option>
          </select>
          <select
            value={tgtId}
            onChange={(e) => setTgtId(e.target.value)}
            className="rounded-lg border border-zinc-200/80 dark:border-white/[0.08] bg-surface-1 px-2.5 py-1.5 text-zinc-900 dark:text-zinc-100"
          >
            {nodes.map((n) => (
              <option key={n.id} value={n.id}>
                {n.title}
              </option>
            ))}
          </select>
          <Button
            type="submit"
            size="sm"
            variant="primary"
            disabled={!srcId || !tgtId || srcId === tgtId}
          >
            Add link
          </Button>
        </form>
      )}

      {/* Interactive Staggered Spatial Canvas */}
      <div className="relative shrink-0 max-h-[75vh] overflow-auto rounded-xl border border-zinc-200/80 dark:border-white/[0.07] bg-zinc-50/70 dark:bg-surface-0 p-3">
        <svg
          ref={svgRef}
          viewBox={`0 0 ${VIEWBOX_W} ${viewHeight}`}
          onPointerMove={handlePointerMove}
          onPointerUp={handlePointerUp}
          onPointerLeave={handlePointerUp}
          className="relative z-10 w-full min-w-[760px] select-none"
        >
          <defs>
            <marker
              id="arrow-edge"
              viewBox="0 0 10 10"
              refX="8"
              refY="5"
              markerWidth="5"
              markerHeight="5"
              orient="auto-start-reverse"
            >
              <path d="M 0 1 L 10 5 L 0 9 z" fill="#818cf8" />
            </marker>
          </defs>

          {/* Hierarchical Parent Dashed Links */}
          {nodes
            .filter((n) => n.parent_id && positions[n.parent_id] && positions[n.id])
            .map((n) => {
              const from = positions[n.parent_id!];
              const to = positions[n.id];
              return (
                <line
                  key={`parent-${n.id}`}
                  x1={from.x}
                  y1={from.y}
                  x2={to.x}
                  y2={to.y}
                  stroke="#71717a"
                  strokeDasharray="4 5"
                  strokeWidth={1.25}
                  opacity={0.45}
                />
              );
            })}

          {/* Curved Causal Edges */}
          {edgeShapes.map(({ edge, d, color }) => (
            <path
              key={edge.id}
              d={d}
              fill="none"
              stroke={color}
              strokeWidth={1.75}
              markerEnd="url(#arrow-edge)"
              opacity={0.7}
            />
          ))}

          {/* Draggable Node Cards */}
          {nodes.map((node) => {
            const pos = positions[node.id] || { x: 520, y: 205 };
            const minClearance = Number(node.access_policy?.min_clearance ?? 1);
            const topBarColor =
              node.status === "blocked"
                ? "bg-rose-500"
                : node.status === "review"
                ? "bg-amber-400"
                : "bg-brand-500";

            return (
              <foreignObject
                key={node.id}
                x={pos.x - 125}
                y={pos.y - 56}
                width={250}
                height={112}
              >
                <div
                  role="button"
                  tabIndex={0}
                  onPointerDown={(e) => {
                    dragRef.current = {
                      id: node.id,
                      startClientX: e.clientX,
                      startClientY: e.clientY,
                      origX: pos.x,
                      origY: pos.y,
                      moved: false,
                    };
                  }}
                  onClick={() => {
                    if (!dragRef.current?.moved) {
                      onSelectNode(node.id);
                    }
                  }}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" || e.key === " ") {
                      e.preventDefault();
                      onSelectNode(node.id);
                    }
                  }}
                  className={cn(
                    "relative flex h-full w-full flex-col justify-between overflow-hidden rounded-xl border bg-surface-1/95 p-3.5 text-left shadow-sm transition-colors cursor-grab active:cursor-grabbing hover:border-brand-500/60",
                    node.status === "blocked"
                      ? "border-rose-500/40"
                      : "border-zinc-200/80 dark:border-white/[0.1]"
                  )}
                >
                  <div className={cn("absolute inset-x-0 top-0 h-0.5", topBarColor)} />

                  <div className="flex items-center justify-between gap-1">
                    <span className="rounded-md bg-zinc-900/[0.05] dark:bg-white/[0.06] px-1.5 py-0.5 text-[11px] font-medium capitalize text-zinc-600 dark:text-zinc-300">
                      {node.node_type}
                    </span>
                    <div className="flex items-center gap-1.5">
                      {node.active_live_room_id && (
                        <Radio className="h-3 w-3 text-emerald-500 animate-pulse" />
                      )}
                      {minClearance > 1 && (
                        <Lock className="h-3 w-3 text-zinc-400" />
                      )}
                    </div>
                  </div>

                  <div className="text-[12.5px] font-semibold text-zinc-950 dark:text-zinc-100 line-clamp-2 leading-snug">
                    {node.title}
                  </div>

                  <div className="flex items-center justify-between text-[10.5px] text-zinc-500">
                    <span>{count(node.open_tasks_count, "open task")}</span>
                    {node.pending_mutations_count > 0 ? (
                      <span className="text-brand-500 dark:text-brand-400 font-medium">
                        {node.pending_mutations_count} to approve
                      </span>
                    ) : (
                      <span
                        className={cn(
                          "font-medium",
                          node.status === "blocked"
                            ? "text-rose-400"
                            : "text-emerald-500 dark:text-emerald-400"
                        )}
                      >
                        {node.status === "review" ? "in review" : node.status}
                      </span>
                    )}
                  </div>
                </div>
              </foreignObject>
            );
          })}

          {/* Edge labels, last so that no card covers them */}
          {edgeShapes.map(({ edge, color, labelX, labelY }) => (
            <g key={edge.id} className="pointer-events-none">
              <rect
                x={labelX - 44}
                y={labelY - 10}
                width={88}
                height={20}
                rx={10}
                className="fill-white dark:fill-zinc-900"
                stroke={color}
                strokeOpacity={0.5}
                strokeWidth={1}
              />
              <text
                x={labelX}
                y={labelY + 3.5}
                textAnchor="middle"
                className="fill-zinc-800 dark:fill-zinc-100"
                fontSize="11"
              >
                {relationWords(edge.relation_type)}
              </text>
            </g>
          ))}
        </svg>
      </div>

      {/* Edge Registry */}
      {edges.length > 0 && (
        <div className="grid gap-2.5 md:grid-cols-2 lg:grid-cols-3">
          {edges.map((e) => {
            const src = nodeMap.get(e.source_node_id);
            const tgt = nodeMap.get(e.target_node_id);
            if (!src || !tgt) return null;
            return (
              <div
                key={e.id}
                className="group flex items-center justify-between gap-2 rounded-lg border border-zinc-200/80 dark:border-white/[0.07] bg-zinc-50/40 dark:bg-white/[0.02] px-3.5 py-2.5 text-xs"
              >
                <div className="flex items-center gap-1.5 min-w-0">
                  <span className="truncate font-medium text-zinc-800 dark:text-zinc-200">
                    {src.title}
                  </span>
                  <Badge tone={e.relation_type === "blocks" ? "rose" : "indigo"}>
                    {relationWords(e.relation_type)} <ArrowRight className="h-2.5 w-2.5" />
                  </Badge>
                  <span className="truncate font-medium text-zinc-800 dark:text-zinc-200">
                    {tgt.title}
                  </span>
                </div>
                <button
                  onClick={() => onDeleteEdge(src.id, e.id)}
                  aria-label="Remove link"
                  className="opacity-0 group-hover:opacity-100 focus-visible:opacity-100 [@media(pointer:coarse)]:opacity-100 rounded-md p-1 text-zinc-400 hover:text-rose-500 transition-opacity"
                  title="Remove link"
                >
                  <Trash2 className="h-3 w-3" />
                </button>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
