"use client";

import { useEffect, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import {
  ArrowUpRight,
  Calendar,
  CheckSquare,
  FolderKanban,
  Gavel,
  Inbox,
  Lock,
  Mail,
  MessageSquare,
  Network,
  Plus,
  Search,
  Settings,
  ShieldCheck,
  Bot,
  Video,
} from "lucide-react";
import { api } from "@/lib/api";
import { clearanceLabel, cn, formatRelativeTime } from "@/lib/utils";
import type {
  DecisionSearchHit,
  GuardrailQueryResponse,
  Participant,
  WorkNodeSummary,
} from "@/lib/types";
import { Modal } from "@/components/ui/modal";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";

export function CommandPaletteModal({
  open,
  onClose,
  actor,
  actorOverride,
  workNodes,
  onJumpToNode,
  onSelectView,
  onOpenBridge,
  onOpenSettings,
  onOpenCreateNode,
  onStartLiveRoom,
}: {
  open: boolean;
  onClose: () => void;
  actor: Participant;
  actorOverride: string | null;
  workNodes: WorkNodeSummary[];
  onJumpToNode: (nodeId: string) => void;
  onSelectView: (view: "focus" | "chat" | "meetings" | "tasks" | "graph") => void;
  onOpenBridge: () => void;
  onOpenSettings: () => void;
  onOpenCreateNode: () => void;
  onStartLiveRoom: () => void;
}) {
  const [query, setQuery] = useState("");
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState<GuardrailQueryResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  const [decisions, setDecisions] = useState<DecisionSearchHit[]>([]);

  const trimmed = query.trim();
  const qLower = trimmed.toLowerCase();

  useEffect(() => {
    setDecisions([]);
    if (!open || trimmed.length < 2) return;
    let stale = false;
    const timer = setTimeout(() => {
      api
        .searchDecisions(actorOverride, trimmed)
        .then((hits) => !stale && setDecisions(hits))
        .catch(() => {});
    }, 200);
    return () => {
      stale = true;
      clearTimeout(timer);
    };
  }, [open, trimmed, actorOverride]);

  const matchingNodes = workNodes.filter(
    (n) =>
      !qLower ||
      n.title.toLowerCase().includes(qLower) ||
      n.node_type.toLowerCase().includes(qLower)
  );

  const quickNav = [
    { label: "Go to Needs you", icon: Inbox, action: () => onSelectView("focus") },
    { label: "Go to User Chat & DMs", icon: MessageSquare, action: () => onSelectView("chat") },
    { label: "Go to Meetings & Calendar", icon: Calendar, action: () => onSelectView("meetings") },
    { label: "Go to Tasks Board", icon: CheckSquare, action: () => onSelectView("tasks") },
    { label: "Go to Map", icon: Network, action: () => onSelectView("graph") },
    { label: "Open Email", icon: Mail, action: onOpenBridge },
    { label: "New project", icon: Plus, action: onOpenCreateNode },
    { label: "Start a call", icon: Video, action: onStartLiveRoom },
    { label: "Open Workspace Settings", icon: Settings, action: onOpenSettings },
  ].filter((item) => !qLower || item.label.toLowerCase().includes(qLower));

  const nodeHits = matchingNodes.slice(0, 6);
  const actionHits = quickNav.slice(0, 7);
  const options: (() => void)[] = [
    ...nodeHits.map((n) => () => onJumpToNode(n.id)),
    ...actionHits.map((item) => item.action),
    ...decisions.map((d) => () => onJumpToNode(d.work_node_id)),
  ];
  // Enter opens the highlighted result; with none (nothing typed, a question, no match) it asks.
  const [picked, setPicked] = useState<number | null>(null);
  useEffect(() => setPicked(null), [trimmed, open]);
  const byDefault = trimmed && !trimmed.endsWith("?") && nodeHits.length + actionHits.length > 0 ? 0 : -1;
  const active = result ? -1 : Math.min(picked ?? byDefault, options.length - 1);
  const highlight = (i: number) => i === active && "bg-brand-500/10 ring-1 ring-inset ring-brand-500/40";

  const onSearchKey = (e: React.KeyboardEvent) => {
    if (result || (e.key !== "ArrowDown" && e.key !== "ArrowUp")) return;
    e.preventDefault();
    setPicked(Math.max(-1, Math.min(options.length - 1, active + (e.key === "ArrowDown" ? 1 : -1))));
  };
  const onEnter = (e: React.FormEvent) => {
    e.preventDefault();
    if (active < 0) return void runAiQuery();
    options[active]();
    onClose();
  };

  const runAiQuery = async () => {
    if (!query.trim()) return;
    setLoading(true);
    setError(null);
    try {
      const res = await api.queryGraph(actorOverride, query.trim());
      setResult(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Query failed");
    } finally {
      setLoading(false);
    }
  };

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Search or ask"
      subtitle={`Jump anywhere or ask DecisionContext AI (${actor.name} · ${clearanceLabel(
        actor.clearance_level
      )})`}
      maxWidth="max-w-2xl"
    >
      <div className="space-y-4">
        <form
          onSubmit={onEnter}
          className="flex items-center gap-2.5 rounded-lg border border-zinc-200/90 dark:border-white/[0.1] bg-surface-0 px-3.5 py-2 focus-within:border-brand-500/60 focus-within:ring-2 focus-within:ring-brand-500/15"
        >
          <Search className="h-4 w-4 text-zinc-400 shrink-0" />
          <input
            autoFocus
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
              setResult(null);
            }}
            onKeyDown={onSearchKey}
            aria-label="Search or ask a question"
            placeholder="Find a project or decision, or ask a question"
            className="min-w-0 flex-1 bg-transparent text-[13px] text-zinc-900 dark:text-zinc-100 placeholder:text-zinc-400 focus:outline-hidden"
          />
          <Button
            type="button"
            size="sm"
            variant="primary"
            disabled={loading || !query.trim()}
            onClick={() => void runAiQuery()}
          >
            <Bot className="h-3.5 w-3.5" />
            {loading ? "Thinking..." : "Ask"}
          </Button>
        </form>

        {!result && trimmed && (
          <p className="px-1 text-[11.5px] text-zinc-500">
            {active < 0 ? "Enter asks the AI." : "Enter opens the highlighted result. End with ? to ask the AI."}{" "}
            Use the arrow keys to choose.
          </p>
        )}

        {error && (
          <div className="rounded-lg border border-rose-500/30 bg-rose-500/10 p-3 text-xs text-rose-700 dark:text-rose-300">
            {error}
          </div>
        )}

        {/* Quick Navigation */}
        {!result && (
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-xs">
            <div className="space-y-1">
              <div className="px-2 text-[12px] font-medium text-zinc-400">
                Projects
              </div>
              {matchingNodes.length === 0 ? (
                <div className="px-2 py-2 text-zinc-500">No matching nodes</div>
              ) : (
                nodeHits.map((n, i) => (
                  <button
                    key={n.id}
                    type="button"
                    onClick={() => {
                      onJumpToNode(n.id);
                      onClose();
                    }}
                    className={cn("flex w-full items-center justify-between gap-2 rounded-lg px-2.5 py-2 text-left text-zinc-800 dark:text-zinc-200 hover:bg-zinc-900/[0.04] dark:hover:bg-white/[0.05] transition-colors", highlight(i))}
                  >
                    <span className="flex items-center gap-2 min-w-0">
                      <FolderKanban className="h-3.5 w-3.5 text-brand-400 shrink-0" />
                      <span className="truncate font-medium">{n.title}</span>
                    </span>
                    <span className="font-mono text-[10px] text-zinc-400">
                      v{n.spec_version}
                    </span>
                  </button>
                ))
              )}
            </div>

            <div className={quickNav.length ? "space-y-1" : "hidden"}>
              <div className="px-2 text-[12px] font-medium text-zinc-400">
                Actions &amp; Views
              </div>
              {actionHits.map((item, i) => {
                const Icon = item.icon;
                return (
                  <button
                    key={item.label}
                    type="button"
                    onClick={() => {
                      item.action();
                      onClose();
                    }}
                    className={cn("flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-left text-zinc-700 dark:text-zinc-300 hover:bg-zinc-900/[0.04] dark:hover:bg-white/[0.05] transition-colors", highlight(nodeHits.length + i))}
                  >
                    <Icon className="h-3.5 w-3.5 text-zinc-400 shrink-0" />
                    <span>{item.label}</span>
                  </button>
                );
              })}
            </div>
          </div>
        )}

        {/* Past decisions */}
        {!result && decisions.length > 0 && (
          <div className="space-y-1 text-xs">
            <div className="px-2 text-[12px] font-medium text-zinc-400">Decisions</div>
            {decisions.map((d, i) => (
              <button
                key={d.mutation_id}
                type="button"
                onClick={() => {
                  onJumpToNode(d.work_node_id);
                  onClose();
                }}
                className={cn("flex w-full items-start gap-2 rounded-lg px-2.5 py-2 text-left hover:bg-zinc-900/[0.04] dark:hover:bg-white/[0.05] transition-colors", highlight(nodeHits.length + actionHits.length + i))}
              >
                <Gavel className="mt-0.5 h-3.5 w-3.5 shrink-0 text-zinc-400" />
                <span className="min-w-0 flex-1">
                  <span className="block font-medium text-zinc-800 dark:text-zinc-200">{d.title}</span>
                  {(d.review_note || d.rationale) && (
                    <span className="line-clamp-2 text-[11.5px] text-zinc-500">
                      {d.review_note || d.rationale}
                    </span>
                  )}
                  <span className="block truncate text-[11px] text-zinc-400">
                    {d.work_node_title}
                    {d.reviewed_by_name && ` · ${d.reviewed_by_name}`} · {formatRelativeTime(d.decided_at)}
                  </span>
                </span>
                <Badge tone={d.approval_status === "approved" ? "emerald" : "rose"}>
                  {d.approval_status}
                </Badge>
              </button>
            ))}
          </div>
        )}

        {/* AI Query Answer + Provenance */}
        {result && (
          <div className="space-y-3 border-t border-zinc-200/70 dark:border-white/[0.07] pt-3">
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-zinc-200/80 dark:border-white/[0.08] bg-zinc-50/40 dark:bg-white/[0.02] px-3 py-2 text-[11px]">
              <span className="flex items-center gap-1.5 font-medium text-emerald-700 dark:text-emerald-300">
                <ShieldCheck className="h-3.5 w-3.5" />
                Scoped to {result.security_audit.actor_name} (L
                {result.security_audit.clearance_level})
              </span>
              <div className="flex items-center gap-2 font-mono text-[10.5px] text-zinc-500">
                <span>
                  {result.security_audit.authorized_nodes}/
                  {result.security_audit.evaluated_nodes} nodes authorized
                </span>
                {result.security_audit.redacted_count > 0 && (
                  <Badge tone="amber">
                    <Lock className="h-2.5 w-2.5" />
                    {result.security_audit.redacted_count} Redacted
                  </Badge>
                )}
                <button
                  type="button"
                  onClick={() => setResult(null)}
                  className="text-brand-400 hover:underline ml-1"
                >
                  Clear
                </button>
              </div>
            </div>

            <div className="prose prose-sm dark:prose-invert max-w-none rounded-lg border border-zinc-200/80 dark:border-white/[0.08] bg-surface-0 p-4 text-[13px] leading-relaxed">
              <ReactMarkdown remarkPlugins={[remarkGfm]}>
                {result.answer}
              </ReactMarkdown>
            </div>

            {result.citations.length > 0 && (
              <div className="space-y-1.5">
                <div className="text-[12px] font-medium text-zinc-400">
                  Where this comes from
                </div>
                <div className="space-y-1.5">
                  {result.citations.map((cit, idx) => (
                    <button
                      key={`${cit.work_node_id}-${idx}`}
                      onClick={() => {
                        onJumpToNode(cit.work_node_id);
                        onClose();
                      }}
                      className="flex w-full items-start justify-between gap-3 rounded-lg border border-zinc-200/80 dark:border-white/[0.08] bg-surface-0 p-3 text-left hover:border-brand-500/45 transition-colors"
                    >
                      <div className="min-w-0">
                        <div className="flex items-center gap-2 text-xs font-medium text-brand-500 dark:text-brand-400">
                          <span>{cit.work_node_title}</span>
                          {cit.mutation_id && (
                            <span className="font-mono text-[10px] text-zinc-400">
                              {cit.mutation_id}
                            </span>
                          )}
                        </div>
                        <p className="mt-0.5 text-[11.5px] text-zinc-500 line-clamp-2">
                          {cit.excerpt}
                        </p>
                      </div>
                      <ArrowUpRight className="h-3.5 w-3.5 text-zinc-400 shrink-0 mt-0.5" />
                    </button>
                  ))}
                </div>
              </div>
            )}
          </div>
        )}
      </div>
    </Modal>
  );
}
