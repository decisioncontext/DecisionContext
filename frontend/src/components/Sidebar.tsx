"use client";

import { useEffect, useState } from "react";
import {
  AlertTriangle,
  Building2,
  Calendar,
  CheckSquare,
  ChevronRight,
  Cpu,
  FolderKanban,
  Inbox,
  Lock,
  Mail,
  MessageSquare,
  Network,
  Plus,
  Radio,
  Settings,
  Scale,
} from "lucide-react";
import { BrandMark } from "@/components/ui/brand-mark";
import { SearchField } from "@/components/ui/people-search";
import { cn, count } from "@/lib/utils";
import type {
  MCPToolDescriptor,
  Participant,
  WorkNodeSummary,
  WorkspaceSettings,
} from "@/lib/types";

function NodeTypeIcon({ type }: { type: WorkNodeSummary["node_type"] }) {
  switch (type) {
    case "incident":
      return <AlertTriangle className="h-3.5 w-3.5 text-rose-500 shrink-0" />;
    case "client":
      return <Building2 className="h-3.5 w-3.5 text-amber-600 dark:text-amber-400 shrink-0" />;
    case "decision":
      return <Scale className="h-3.5 w-3.5 text-zinc-500 dark:text-zinc-400 shrink-0" />;
    case "feature":
      return <Cpu className="h-3.5 w-3.5 text-zinc-500 dark:text-zinc-400 shrink-0" />;
    default:
      return <FolderKanban className="h-3.5 w-3.5 text-brand-600 dark:text-brand-400 shrink-0" />;
  }
}

export function Sidebar({
  workspaceName,
  activeView,
  selectedNodeId,
  workNodes,
  participants,
  mcpTools,
  settings,
  focusCount,
  chatUnreadCount,
  meetingsCount,
  liveMeetingsCount,
  tasksCount,
  wsConnected,
  open,
  onClose,
  onSelectFocus,
  onSelectChat,
  onSelectMeetings,
  onSelectTasks,
  onSelectNode,
  onSelectGraph,
  onOpenBridge,
  unmatchedEmails,
  onOpenCreateNode,
  onOpenSettings,
}: {
  workspaceName: string;
  activeView: "focus" | "chat" | "meetings" | "tasks" | "node" | "graph";
  selectedNodeId: string | null;
  workNodes: WorkNodeSummary[];
  participants: Participant[];
  mcpTools: MCPToolDescriptor[];
  settings: WorkspaceSettings | null;
  focusCount: number;
  chatUnreadCount: number;
  meetingsCount: number;
  liveMeetingsCount: number;
  tasksCount: number;
  wsConnected: boolean;
  /** Small screens only: the sidebar is a drawer there, and always visible from `lg` up. */
  open: boolean;
  onClose: () => void;
  onSelectFocus: () => void;
  onSelectChat: () => void;
  onSelectMeetings: () => void;
  onSelectTasks: () => void;
  onSelectNode: (nodeId: string) => void;
  onSelectGraph: () => void;
  onOpenBridge: () => void;
  unmatchedEmails: number;
  onOpenCreateNode: () => void;
  onOpenSettings: () => void;
}) {
  const [nodeQuery, setNodeQuery] = useState("");
  const thenClose = (action: () => void) => () => {
    action();
    onClose();
  };
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);
  const nodeWords = nodeQuery.trim().toLowerCase().split(/\s+/).filter(Boolean);
  const nodeMatches = nodeWords.length
    ? workNodes.filter((n) => nodeWords.every((w) => n.title.toLowerCase().includes(w)))
    : null;
  const nodeIds = new Set(workNodes.map((n) => n.id));
  const roots = workNodes.filter((n) => !n.parent_id || !nodeIds.has(n.parent_id));
  const childrenMap = new Map<string, WorkNodeSummary[]>();
  for (const n of workNodes) {
    if (n.parent_id) {
      const arr = childrenMap.get(n.parent_id) || [];
      arr.push(n);
      childrenMap.set(n.parent_id, arr);
    }
  }

  const agents = participants.filter((p) => p.kind === "agent" && p.is_active);
  const connectedMcp = mcpTools.filter((t) => t.status === "connected").length;

  const renderNodeRow = (node: WorkNodeSummary, depth = 0) => {
    const isSelected = activeView === "node" && selectedNodeId === node.id;
    const minClearance = Number(node.access_policy?.min_clearance ?? 1);
    // Search results are a flat list, so a match is never shown twice.
    const children = nodeMatches ? [] : childrenMap.get(node.id) || [];
    const totalPending =
      node.pending_mutations_count + node.awaiting_approval_tasks_count;

    return (
      <div key={node.id}>
        <button
          onClick={thenClose(() => onSelectNode(node.id))}
          style={{ paddingLeft: `${10 + depth * 14}px` }}
          className={cn(
            "group flex w-full items-center gap-2 rounded-md pr-2.5 py-[5px] text-left text-[13px] transition-colors duration-100",
            isSelected
              ? "bg-surface-1 dark:bg-white/[0.07] text-zinc-950 dark:text-white shadow-[0_1px_2px_rgba(19,22,21,0.06),0_0_0_1px_rgba(19,22,21,0.05)] dark:shadow-none font-medium"
              : "text-zinc-600 dark:text-zinc-400 hover:bg-zinc-900/[0.045] dark:hover:bg-white/[0.045] hover:text-zinc-950 dark:hover:text-zinc-100"
          )}
        >
          {depth > 0 && (
            <ChevronRight className="h-3 w-3 text-zinc-400/70 shrink-0 -ml-1" />
          )}
          <NodeTypeIcon type={node.node_type} />
          <span
            className={cn(
              "truncate flex-1",
              !isSelected && (node.changes_since_view ?? 0) > 0 && "font-semibold text-zinc-900 dark:text-zinc-100"
            )}
          >
            {node.title}
          </span>
          <div className="flex items-center gap-1.5 shrink-0">
            {node.active_live_room_id && (
              <span
                className="flex items-center rounded-full bg-emerald-500/15 p-0.5 text-emerald-500"
                title="Live room in progress"
              >
                <Radio className="h-2.5 w-2.5 animate-pulse" />
              </span>
            )}
            {minClearance > 1 && (
              <span title={`Clearance L${minClearance}+`}>
                <Lock className="h-2.5 w-2.5 text-zinc-400/75" />
              </span>
            )}
            {!isSelected && (node.changes_since_view ?? 0) > 0 && totalPending === 0 && (
              <span
                className="h-1.5 w-1.5 rounded-full bg-brand-500"
                title={`${count(node.changes_since_view ?? 0, "update")} since you last looked`}
              />
            )}
            {totalPending > 0 && (
              <span className="inline-flex h-4 min-w-[16px] items-center justify-center rounded-full bg-brand-600 px-1.5 text-[10.5px] font-semibold tabular-nums text-white dark:bg-brand-500 dark:text-brand-950">
                {totalPending}
              </span>
            )}
            {node.status === "blocked" && (
              <span className="h-1.5 w-1.5 rounded-full bg-rose-500 shrink-0" />
            )}
          </div>
        </button>
        {children.map((child) => renderNodeRow(child, depth + 1))}
      </div>
    );
  };

  return (
    <>
    {open && (
      <div className="fixed inset-0 z-30 bg-zinc-950/40 lg:hidden" onClick={onClose} aria-hidden />
    )}
    <aside
      className={cn(
        "fixed inset-y-0 left-0 z-40 flex h-full w-[280px] shrink-0 flex-col bg-surface-0 px-2.5 py-3 transition-[transform,visibility] duration-200 lg:visible lg:static lg:z-auto lg:w-[252px] lg:translate-x-0 lg:bg-transparent lg:transition-none",
        open ? "visible translate-x-0 shadow-2xl lg:shadow-none" : "invisible -translate-x-full"
      )}
    >
      {/* Workspace Brand Lockup */}
      <div className="flex items-center justify-between px-2 pb-3">
        <div className="flex items-center gap-2.5 min-w-0">
          <BrandMark className="bg-brand-700 text-white dark:bg-brand-500 dark:text-brand-950" />
          <div className="min-w-0">
            <div className="text-[14px] font-semibold tracking-tight text-zinc-950 dark:text-zinc-100 truncate">
              {workspaceName}
            </div>
            <div className="flex items-center gap-1.5 text-[12px] text-zinc-500 dark:text-zinc-400">
              <span
                className={cn(
                  "h-1.5 w-1.5 rounded-full",
                  wsConnected ? "bg-emerald-500" : "bg-zinc-400"
                )}
              />
              <span>{wsConnected ? "Live" : "Reconnecting"}</span>
            </div>
          </div>
        </div>
        <button
          onClick={thenClose(onOpenSettings)}
          className="rounded-lg p-1.5 text-zinc-400 hover:bg-zinc-900/[0.05] dark:hover:bg-white/[0.06] hover:text-zinc-700 dark:hover:text-zinc-200 transition-colors"
          title="Workspace settings"
          aria-label="Workspace settings"
        >
          <Settings className="h-3.5 w-3.5" />
        </button>
      </div>

      {/* Primary Navigation */}
      <div className="px-1 pb-2">
        <div className="px-2 pb-1.5 text-[12px] font-medium text-zinc-400 dark:text-zinc-400">
          Workspace
        </div>
        <div className="space-y-0.5">
          <button
            onClick={thenClose(onSelectFocus)}
            className={cn(
              "flex w-full items-center justify-between rounded-md px-2.5 py-[5px] text-[13.5px] transition-colors duration-100",
              activeView === "focus"
                ? "bg-surface-1 dark:bg-white/[0.07] text-zinc-950 dark:text-white shadow-[0_1px_2px_rgba(19,22,21,0.06),0_0_0_1px_rgba(19,22,21,0.05)] dark:shadow-none"
                : "text-zinc-600 dark:text-zinc-400 hover:bg-zinc-900/[0.045] dark:hover:bg-white/[0.045] hover:text-zinc-950 dark:hover:text-zinc-100"
            )}
          >
            <span className="flex items-center gap-2.5">
              <Inbox className="h-4 w-4 text-zinc-500 dark:text-zinc-400" />
              Needs you
            </span>
            {focusCount > 0 && (
              <span className="inline-flex h-4 min-w-[18px] items-center justify-center rounded-full bg-brand-600 px-1.5 text-[10.5px] font-semibold tabular-nums text-white dark:bg-brand-500 dark:text-brand-950">
                {focusCount}
              </span>
            )}
          </button>

          <button
            onClick={thenClose(onSelectChat)}
            className={cn(
              "flex w-full items-center justify-between rounded-md px-2.5 py-[5px] text-[13.5px] transition-colors duration-100",
              activeView === "chat"
                ? "bg-surface-1 dark:bg-white/[0.07] text-zinc-950 dark:text-white shadow-[0_1px_2px_rgba(19,22,21,0.06),0_0_0_1px_rgba(19,22,21,0.05)] dark:shadow-none"
                : "text-zinc-600 dark:text-zinc-400 hover:bg-zinc-900/[0.045] dark:hover:bg-white/[0.045] hover:text-zinc-950 dark:hover:text-zinc-100"
            )}
          >
            <span className="flex items-center gap-2.5">
              <MessageSquare className="h-4 w-4 text-zinc-500 dark:text-zinc-400" />
              Chat
            </span>
            {chatUnreadCount > 0 && (
              <span className="inline-flex h-4 min-w-[18px] items-center justify-center rounded-full bg-indigo-500 px-1.5 text-[10.5px] font-semibold tabular-nums text-white">
                {chatUnreadCount}
              </span>
            )}
          </button>

          <button
            onClick={thenClose(onSelectMeetings)}
            className={cn(
              "flex w-full items-center justify-between rounded-md px-2.5 py-[5px] text-[13.5px] transition-colors duration-100",
              activeView === "meetings"
                ? "bg-surface-1 dark:bg-white/[0.07] text-zinc-950 dark:text-white shadow-[0_1px_2px_rgba(19,22,21,0.06),0_0_0_1px_rgba(19,22,21,0.05)] dark:shadow-none"
                : "text-zinc-600 dark:text-zinc-400 hover:bg-zinc-900/[0.045] dark:hover:bg-white/[0.045] hover:text-zinc-950 dark:hover:text-zinc-100"
            )}
          >
            <span className="flex items-center gap-2.5">
              <Calendar className="h-4 w-4 text-zinc-500 dark:text-zinc-400" />
              Meetings
            </span>
            <span className="flex items-center gap-1.5">
              {liveMeetingsCount > 0 && (
                <span className="h-2 w-2 rounded-full bg-emerald-500 animate-pulse" />
              )}
              {meetingsCount > 0 && (
                <span className="text-[12px] tabular-nums text-zinc-400 dark:text-zinc-400">
                  {meetingsCount}
                </span>
              )}
            </span>
          </button>

          <button
            onClick={thenClose(onSelectTasks)}
            className={cn(
              "flex w-full items-center justify-between rounded-md px-2.5 py-[5px] text-[13.5px] transition-colors duration-100",
              activeView === "tasks"
                ? "bg-surface-1 dark:bg-white/[0.07] text-zinc-950 dark:text-white shadow-[0_1px_2px_rgba(19,22,21,0.06),0_0_0_1px_rgba(19,22,21,0.05)] dark:shadow-none"
                : "text-zinc-600 dark:text-zinc-400 hover:bg-zinc-900/[0.045] dark:hover:bg-white/[0.045] hover:text-zinc-950 dark:hover:text-zinc-100"
            )}
          >
            <span className="flex items-center gap-2.5">
              <CheckSquare className="h-4 w-4 text-zinc-500 dark:text-zinc-400" />
              Tasks
            </span>
            {tasksCount > 0 && (
              <span className="text-[12px] tabular-nums text-zinc-400 dark:text-zinc-400">
                {tasksCount}
              </span>
            )}
          </button>

          <button
            onClick={thenClose(onSelectGraph)}
            className={cn(
              "flex w-full items-center justify-between rounded-md px-2.5 py-[5px] text-[13.5px] transition-colors duration-100",
              activeView === "graph"
                ? "bg-surface-1 dark:bg-white/[0.07] text-zinc-950 dark:text-white shadow-[0_1px_2px_rgba(19,22,21,0.06),0_0_0_1px_rgba(19,22,21,0.05)] dark:shadow-none"
                : "text-zinc-600 dark:text-zinc-400 hover:bg-zinc-900/[0.045] dark:hover:bg-white/[0.045] hover:text-zinc-950 dark:hover:text-zinc-100"
            )}
          >
            <span className="flex items-center gap-2.5">
              <Network className="h-4 w-4 text-zinc-500 dark:text-zinc-400" />
              Map
            </span>
            <span className="text-[12px] tabular-nums text-zinc-400 dark:text-zinc-400">
              {workNodes.length}
            </span>
          </button>

          <button
            onClick={thenClose(onOpenBridge)}
            className="flex w-full items-center justify-between rounded-md px-2.5 py-[5px] text-[13.5px] text-zinc-600 dark:text-zinc-400 hover:bg-zinc-900/[0.045] dark:hover:bg-white/[0.045] hover:text-zinc-950 dark:hover:text-zinc-100 transition-colors duration-100"
          >
            <span className="flex items-center gap-2.5">
              <Mail className="h-4 w-4 text-zinc-500 dark:text-zinc-400" />
              Email
            </span>
            {unmatchedEmails > 0 && (
              <span title="Emails that need a project" className="text-[12px] tabular-nums text-amber-700 dark:text-amber-400">
                {unmatchedEmails} new
              </span>
            )}
          </button>
        </div>
      </div>

      {/* Hierarchical Work Nodes */}
      <div className="flex-1 overflow-y-auto px-1 pt-2 pb-2">
        <div className="mb-1.5 flex items-center justify-between px-2">
          <span className="text-[12px] font-medium text-zinc-400 dark:text-zinc-400">
            Projects
          </span>
          <button
            onClick={thenClose(onOpenCreateNode)}
            className="rounded-md p-0.5 text-zinc-400 hover:bg-zinc-900/[0.06] dark:hover:bg-white/[0.08] hover:text-zinc-700 dark:hover:text-zinc-200 transition-colors"
            title="New project"
            aria-label="New project"
          >
            <Plus className="h-3.5 w-3.5" />
          </button>
        </div>

        {workNodes.length > 10 && (
          <SearchField
            value={nodeQuery}
            onChange={setNodeQuery}
            placeholder="Find a project"
            className="mb-1.5 px-1 [&>svg]:left-3.5"
          />
        )}

        {roots.length === 0 ? (
          <div className="mx-1 mt-2 rounded-lg border border-dashed border-zinc-300/70 dark:border-white/[0.1] p-3 text-center">
            <p className="text-[12.5px] text-zinc-500">No projects yet</p>
            <button
              onClick={thenClose(onOpenCreateNode)}
              className="mt-1.5 text-[12.5px] font-medium text-brand-600 dark:text-brand-400 hover:underline"
            >
              Create a project
            </button>
          </div>
        ) : (
          <div className="space-y-0.5">
            {(nodeMatches || roots).map((n) => renderNodeRow(n, 0))}
            {nodeMatches?.length === 0 && (
              <p className="px-2.5 py-2 text-[12.5px] text-zinc-500">No matching projects</p>
            )}
          </div>
        )}
      </div>

      {/* Minimal AI Runtime Footer */}
      <div className="mt-1 border-t border-zinc-200/70 dark:border-white/[0.06] pt-2.5 px-1">
        <button
          onClick={thenClose(onOpenSettings)}
          className="flex w-full items-center justify-between gap-2 rounded-lg px-2.5 py-2 text-left text-[12px] text-zinc-500 dark:text-zinc-400 hover:bg-zinc-900/[0.04] dark:hover:bg-white/[0.05] hover:text-zinc-900 dark:hover:text-zinc-200 transition-colors"
        >
          <span className="flex items-center gap-2 min-w-0">
            <span
              className={cn(
                "h-1.5 w-1.5 rounded-full shrink-0",
                settings?.ai.error
                  ? "bg-rose-500"
                  : settings?.ai.live
                  ? "bg-emerald-500"
                  : "bg-brand-400"
              )}
            />
            <span
              className={cn("truncate", settings?.ai.error && "text-rose-600 dark:text-rose-400")}
              title={settings?.ai.error ?? undefined}
            >
              {settings?.ai.error ? "AI not working: " : ""}
              {settings?.ai.model || "AI model"}
            </span>
          </span>
          <span className="shrink-0 text-zinc-400 dark:text-zinc-400" title={`${agents.length} agents, ${connectedMcp} connected over MCP`}>
            {agents.length} agents
          </span>
        </button>
      </div>
    </aside>
    </>
  );
}
