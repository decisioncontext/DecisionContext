"use client";

import { useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import {
  ArrowUpRight,
  Bot,
  Columns,
  LayoutList,
  Loader2,
  Play,
  ShieldAlert,
  Trash2,
} from "lucide-react";
import { cn, formatRelativeTime } from "@/lib/utils";
import type {
  ExecutionTask,
  Participant,
  TaskStatus,
  WorkNodeSummary,
} from "@/lib/types";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { ParticipantAvatar } from "@/components/ui/avatar";
import { SearchField } from "@/components/ui/people-search";
import { Modal } from "@/components/ui/modal";

type FilterMode = "all" | "mine" | "agents" | "high_risk";

const COLUMNS: { status: TaskStatus; label: string; dot: string }[] = [
  { status: "todo", label: "Not started", dot: "bg-zinc-400" },
  { status: "in_progress", label: "In progress", dot: "bg-brand-400" },
  { status: "awaiting_approval", label: "Needs approval", dot: "bg-amber-400" },
  { status: "blocked", label: "Blocked", dot: "bg-rose-400" },
  { status: "done", label: "Done", dot: "bg-emerald-400" },
];

const TASK_PAGE = 50;

const PRIORITY_WORDS: Record<ExecutionTask["priority"], string> = {
  p0: "Urgent",
  p1: "High priority",
  p2: "Normal",
  p3: "Low",
};

export function TasksView({
  tasks,
  workNodes,
  participants,
  currentActor,
  onPatchTask,
  onDeleteTask,
  onRunWithAi,
  onOpenNode,
}: {
  tasks: ExecutionTask[];
  workNodes: WorkNodeSummary[];
  participants: Participant[];
  currentActor: Participant;
  onPatchTask: (
    taskId: string,
    payload: { status?: string; assignee_id?: string | null }
  ) => Promise<void>;
  onDeleteTask: (taskId: string) => Promise<void>;
  onRunWithAi: (taskId: string) => Promise<ExecutionTask | void>;
  onOpenNode: (nodeId: string) => void;
}) {
  const [layout, setLayout] = useState<"board" | "list">("board");
  const [filter, setFilter] = useState<FilterMode>("all");
  const [query, setQuery] = useState("");
  // Rows drawn per column (or in the list) before "Show more".
  const [limit, setLimit] = useState(TASK_PAGE);
  const [runningId, setRunningId] = useState<string | null>(null);
  const [outputTask, setOutputTask] = useState<ExecutionTask | null>(null);

  const partMap = new Map(participants.map((p) => [p.id, p]));
  const nodeMap = new Map(workNodes.map((n) => [n.id, n]));

  const words = query.trim().toLowerCase().split(/\s+/).filter(Boolean);
  const filtered = tasks.filter((t) => {
    if (words.length) {
      const who = t.assignee_id ? partMap.get(t.assignee_id) : undefined;
      const text =
        `${t.title} ${nodeMap.get(t.work_node_id)?.title || ""} ${who ? `${who.name} @${who.handle}` : "unassigned"}`.toLowerCase();
      if (!words.every((w) => text.includes(w))) return false;
    }
    if (filter === "mine") return t.assignee_id === currentActor.id;
    if (filter === "agents") {
      const p = t.assignee_id ? partMap.get(t.assignee_id) : undefined;
      return p?.kind === "agent";
    }
    if (filter === "high_risk") return t.risk_level === "high" || t.approval_required;
    return true;
  });

  const handleRunAi = async (task: ExecutionTask) => {
    setRunningId(task.id);
    try {
      const updated = await onRunWithAi(task.id);
      if (updated) setOutputTask(updated);
    } finally {
      setRunningId(null);
    }
  };

  const renderTaskCard = (task: ExecutionTask) => {
    const assignee = task.assignee_id ? partMap.get(task.assignee_id) : undefined;
    const node = nodeMap.get(task.work_node_id);
    const isRunning = runningId === task.id;
    const isGate = task.status === "awaiting_approval";

    return (
      <div
        key={task.id}
        className="group rounded-lg border border-zinc-200/80 dark:border-white/[0.07] bg-surface-1 p-3.5 space-y-2.5 shadow-xs hover:border-zinc-300 dark:hover:border-white/[0.15] transition-all duration-150"
      >
        <div className="flex items-start justify-between gap-2">
          <button
            onClick={() => onOpenNode(task.work_node_id)}
            className="inline-flex items-center gap-1 text-[10.5px] font-medium text-zinc-500 hover:text-brand-400 truncate"
          >
            <span className="truncate">{node?.title || task.work_node_id}</span>
            <ArrowUpRight className="h-2.5 w-2.5 shrink-0" />
          </button>
          <button
            onClick={() => onDeleteTask(task.id)}
            className="opacity-0 group-hover:opacity-100 rounded p-0.5 text-zinc-400 hover:text-rose-500 transition-opacity"
            title="Delete task"
          >
            <Trash2 className="h-3 w-3" />
          </button>
        </div>

        <div className="text-[12.5px] font-medium text-zinc-950 dark:text-zinc-100 leading-snug">
          {task.title}
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          <Badge tone="neutral" className="">
            {PRIORITY_WORDS[task.priority]}
          </Badge>
          {task.risk_level === "high" && <Badge tone="rose">High risk</Badge>}
          {task.status === "proposed" && <Badge tone="purple">Suggested</Badge>}
          {task.agent_output && (
            <button
              onClick={() => setOutputTask(task)}
              className="inline-flex items-center gap-1 rounded-full bg-brand-500/12 px-2 py-0.5 text-[10.5px] font-medium text-brand-500 dark:text-brand-300 hover:underline"
            >
              <Bot className="h-2.5 w-2.5" /> Result
            </button>
          )}
        </div>

        <div className="flex items-center justify-between gap-2 pt-2 border-t border-zinc-200/70 dark:border-white/[0.06]">
          {assignee ? (
            <div className="flex items-center gap-1.5 min-w-0">
              <ParticipantAvatar participant={assignee} size="xs" />
              <span className="truncate text-[11px] text-zinc-500">
                @{assignee.handle}
              </span>
            </div>
          ) : (
            <span className="text-[11px] text-zinc-400">Unassigned</span>
          )}

          <div className="flex items-center gap-1 shrink-0">
            {isGate && (
              <Button
                size="xs"
                variant="secondary"
                title="See why and what it does before you approve"
                onClick={() => onOpenNode(task.work_node_id)}
              >
                Review
              </Button>
            )}
            {!isGate && task.status !== "done" && task.status !== "proposed" && (
              <Button
                size="xs"
                variant="secondary"
                disabled={isRunning}
                onClick={() => handleRunAi(task)}
                title="An AI agent does this task and shows you the result"
              >
                {isRunning ? (
                  <Loader2 className="h-3 w-3 animate-spin" />
                ) : (
                  <Play className="h-3 w-3 text-brand-400" />
                )}
                Let AI do it
              </Button>
            )}
          </div>
        </div>
      </div>
    );
  };

  const showMore = (total: number) =>
    total > limit && (
      <button
        onClick={() => setLimit((n) => n + TASK_PAGE)}
        className="w-full rounded-lg py-2 text-center text-[11.5px] font-medium text-brand-600 dark:text-brand-400 hover:underline"
      >
        Show more ({total - limit} left)
      </button>
    );

  return (
    <div className="flex h-full flex-col overflow-hidden">
      {/* Header Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-zinc-200/70 dark:border-white/[0.06] px-4 sm:px-6 py-3">
        <div className="flex flex-wrap items-center gap-2.5">
          <h2 className="text-sm font-semibold text-zinc-950 dark:text-zinc-100 mr-1">
            Tasks ({filtered.length})
          </h2>
          <div className="flex items-center gap-0.5 rounded-full bg-zinc-900/[0.05] dark:bg-white/[0.05] p-0.5">
            {(
              [
                ["all", "All"],
                ["mine", "Assigned to Me"],
                ["agents", "AI Agents"],
                ["high_risk", "High Risk"],
              ] as [FilterMode, string][]
            ).map(([k, lbl]) => (
              <button
                key={k}
                onClick={() => setFilter(k)}
                className={cn(
                  "rounded-full px-2.5 py-1 text-xs font-medium transition-colors",
                  filter === k
                    ? "bg-white dark:bg-white/[0.1] text-zinc-950 dark:text-white shadow-xs"
                    : "text-zinc-500 hover:text-zinc-900 dark:hover:text-zinc-200"
                )}
              >
                {lbl}
              </button>
            ))}
          </div>
          <SearchField
            value={query}
            onChange={setQuery}
            placeholder="Find by person, task or project"
            className="w-60"
          />
        </div>

        <div className="flex items-center gap-0.5 rounded-full bg-zinc-900/[0.05] dark:bg-white/[0.05] p-0.5">
          <button
            onClick={() => setLayout("board")}
            className={cn(
              "inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-xs font-medium transition-colors",
              layout === "board"
                ? "bg-white dark:bg-white/[0.1] text-zinc-950 dark:text-white shadow-xs"
                : "text-zinc-500"
            )}
          >
            <Columns className="h-3.5 w-3.5" /> Board
          </button>
          <button
            onClick={() => setLayout("list")}
            className={cn(
              "inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-xs font-medium transition-colors",
              layout === "list"
                ? "bg-white dark:bg-white/[0.1] text-zinc-950 dark:text-white shadow-xs"
                : "text-zinc-500"
            )}
          >
            <LayoutList className="h-3.5 w-3.5" /> List
          </button>
        </div>
      </div>

      {/* Borderless Translucent Kanban Board */}
      {layout === "board" ? (
        <div className="flex-1 overflow-x-auto p-5">
          <div className="grid grid-cols-5 gap-3 min-w-[1050px] h-full">
            {COLUMNS.map((col) => {
              const colTasks = filtered.filter((t) =>
                col.status === "todo"
                  ? t.status === "todo" || t.status === "proposed"
                  : t.status === col.status
              );
              return (
                <div
                  key={col.status}
                  className="flex flex-col rounded-xl bg-zinc-100/80 dark:bg-white/[0.025] p-2.5 overflow-hidden"
                >
                  <div className="flex items-center justify-between px-2 py-1.5 mb-1.5">
                    <span className="flex items-center gap-2 text-xs font-semibold text-zinc-800 dark:text-zinc-200">
                      <span className={cn("h-2 w-2 rounded-full", col.dot)} />
                      {col.label}
                    </span>
                    <span className="font-mono text-[11px] text-zinc-400">
                      {colTasks.length}
                    </span>
                  </div>
                  <div className="flex-1 overflow-y-auto space-y-2.5">
                    {colTasks.length === 0 ? (
                      <div className="py-10 text-center text-[11px] text-zinc-400">
                        No tasks
                      </div>
                    ) : (
                      colTasks.slice(0, limit).map(renderTaskCard)
                    )}
                    {showMore(colTasks.length)}
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      ) : (
        /* List Layout */
        <div className="flex-1 overflow-y-auto p-6">
          <div className="mx-auto max-w-4xl rounded-xl border border-zinc-200/80 dark:border-white/[0.07] bg-zinc-50/40 dark:bg-white/[0.015] divide-y divide-zinc-200/70 dark:divide-white/[0.06]">
            {filtered.slice(0, limit).map((task) => {
              const assignee = task.assignee_id
                ? partMap.get(task.assignee_id)
                : undefined;
              const node = nodeMap.get(task.work_node_id);
              const isGate = task.status === "awaiting_approval";
              return (
                <div
                  key={task.id}
                  className="flex flex-wrap items-center justify-between gap-3 px-4 py-3 text-xs"
                >
                  <div className="min-w-0 flex-1 space-y-0.5">
                    <div className="flex items-center gap-2">
                      <span className="font-medium text-zinc-900 dark:text-zinc-100">
                        {task.title}
                      </span>
                      {task.risk_level === "high" && (
                        <Badge tone="rose">
                          <ShieldAlert className="h-2.5 w-2.5" /> HIGH RISK
                        </Badge>
                      )}
                      {task.agent_output && (
                        <button
                          onClick={() => setOutputTask(task)}
                          className="text-[11px] font-medium text-brand-400 hover:underline"
                        >
                          View Deliverable
                        </button>
                      )}
                    </div>
                    <div className="flex items-center gap-2 text-[11px] text-zinc-500">
                      <button
                        onClick={() => onOpenNode(task.work_node_id)}
                        className="hover:text-brand-400"
                      >
                        {node?.title}
                      </button>
                      <span>·</span>
                      <span>{formatRelativeTime(task.updated_at)}</span>
                    </div>
                  </div>

                  <div className="flex items-center gap-2 shrink-0">
                    {assignee && (
                      <div className="flex items-center gap-1.5 text-zinc-500">
                        <ParticipantAvatar participant={assignee} size="xs" />
                        <span>@{assignee.handle}</span>
                      </div>
                    )}
                    {isGate ? (
                      <Button
                        size="xs"
                        variant="secondary"
                        title="See why and what it does before you approve"
                        onClick={() => onOpenNode(task.work_node_id)}
                      >
                        Review
                      </Button>
                    ) : (
                      <select
                        value={task.status}
                        onChange={(e) =>
                          onPatchTask(task.id, { status: e.target.value })
                        }
                        className="rounded-lg border border-zinc-200/80 dark:border-white/[0.08] bg-surface-1 px-2 py-1 text-[11px]"
                      >
                        <option value="todo">Not started</option>
                        <option value="in_progress">In progress</option>
                        <option value="blocked">Blocked</option>
                        <option value="done">Done</option>
                      </select>
                    )}
                    <Button
                      size="xs"
                      variant="secondary"
                      disabled={runningId === task.id || isGate}
                      onClick={() => handleRunAi(task)}
                    >
                      {runningId === task.id ? (
                        <Loader2 className="h-3 w-3 animate-spin" />
                      ) : (
                        <Bot className="h-3 w-3 text-brand-400" />
                      )}
                      Let AI do it
                    </Button>
                  </div>
                </div>
              );
            })}
          </div>
          {showMore(filtered.length)}
        </div>
      )}

      {/* AI Execution Output Viewer */}
      <Modal
        open={Boolean(outputTask)}
        onClose={() => setOutputTask(null)}
        title={outputTask?.title || "AI Execution Deliverable"}
        subtitle="Made by AI. Check it before you rely on it."
        maxWidth="max-w-2xl"
      >
        {outputTask?.agent_output && (
          <div className="prose prose-sm dark:prose-invert max-w-none rounded-lg border border-zinc-200/80 dark:border-white/[0.08] bg-surface-0 p-4 text-[13px] max-h-[60vh] overflow-y-auto">
            <ReactMarkdown remarkPlugins={[remarkGfm]}>
              {outputTask.agent_output}
            </ReactMarkdown>
          </div>
        )}
      </Modal>
    </div>
  );
}
