"use client";

import { useEffect, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import {
  ArrowRight,
  AtSign,
  Bot,
  Check,
  CheckSquare,
  ChevronDown,
  ChevronUp,
  Compass,
  Download,
  Edit3,
  FileText,
  GitCommit,
  Lock,
  MoreHorizontal,
  Paperclip,
  Plus,
  Reply,
  RotateCcw,
  Save,
  Send,
  ShieldAlert,
  Trash2,
  Upload,
  Video,
  X,
} from "lucide-react";
import { clearanceLabel, cn, count, formatRelativeTime, relationWords } from "@/lib/utils";
import type {
  Attachment,
  ExecutionTask,
  NodeEdge,
  NodeStatus,
  Participant,
  Priority,
  StateMutationLog,
  StreamEvent,
  WorkNodeDetail,
  WorkNodeSummary,
} from "@/lib/types";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { ParticipantAvatar } from "@/components/ui/avatar";
import { DiffViewer } from "@/components/ui/diff-viewer";
import { ReviewNote } from "@/components/ui/review-note";
import { Dropdown } from "@/components/ui/dropdown";
import { Modal } from "@/components/ui/modal";
import { RichSpecEditor } from "@/components/RichSpecEditor";
import { ProjectStory } from "@/components/ProjectStory";
import { taskStatusWords, type Story } from "@/lib/story";

type LeftTab = "overview" | "spec" | "tasks" | "attachments" | "history" | "links";
type StreamFilter = "all" | "message" | "agent" | "external";

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

const MUTATION_WORDS: Record<string, string> = {
  pending_approval: "Waiting for approval",
  approved: "Approved",
  auto_applied: "Saved",
  rejected: "Declined",
};

export function WorkNodeWorkspace({
  detail,
  participants,
  allNodes,
  busyAction,
  onPatchNode,
  onDraftSpec,
  onDeleteNode,
  onPostMessage,
  onApproveMutation,
  onRejectMutation,
  onRestoreMutation,
  onCreateTask,
  onPatchTask,
  onDeleteTask,
  onRunTaskWithAi,
  onUploadAttachment,
  onDeleteAttachment,
  onDownloadAttachment,
  onSendOutboundReply,
  onCreateEdge,
  onDeleteEdge,
  onOpenNode,
  stories,
  topSlot,
}: {
  detail: WorkNodeDetail;
  participants: Participant[];
  allNodes: WorkNodeSummary[];
  busyAction: string | null;
  onPatchNode: (payload: {
    title?: string;
    status?: NodeStatus;
    priority?: Priority;
    living_spec?: string;
    base_spec?: string;
    base_spec_version?: number | null;
    rationale?: string;
  }) => Promise<void>;
  onDraftSpec: (brief: string) => Promise<void>;
  onDeleteNode: () => Promise<void>;
  onPostMessage: (content: string) => Promise<void>;
  onApproveMutation: (
    mutationId: string,
    editedAfterState?: Record<string, unknown>,
    note?: string
  ) => Promise<void>;
  onRejectMutation: (mutationId: string, note?: string, sendBack?: boolean) => Promise<void>;
  onRestoreMutation: (mutationId: string) => Promise<void>;
  onCreateTask: (payload: {
    title: string;
    assignee_id: string | null;
    priority: Priority;
    approval_required: boolean;
    risk_level: "low" | "medium" | "high";
  }) => Promise<void>;
  onPatchTask: (
    taskId: string,
    payload: { status?: string; assignee_id?: string | null }
  ) => Promise<void>;
  onDeleteTask: (taskId: string) => Promise<void>;
  onRunTaskWithAi: (taskId: string) => Promise<ExecutionTask | void>;
  onUploadAttachment: (file: File) => Promise<void>;
  onDeleteAttachment: (attachmentId: string) => Promise<void>;
  onDownloadAttachment: (attachment: Attachment) => Promise<void>;
  onSendOutboundReply: (payload: {
    external_to: string;
    subject: string;
    body: string;
    in_reply_to_event_id: string;
  }) => Promise<void>;
  onCreateEdge: (
    targetId: string,
    relationType: NodeEdge["relation_type"]
  ) => Promise<void>;
  onDeleteEdge: (edgeId: string) => Promise<void>;
  onOpenNode: (nodeId: string) => void;
  /** What led to what on this project, newest first. */
  stories: Story[];
  /** Rendered in the overview under the summary (the catch-up brief). */
  topSlot?: React.ReactNode;
}) {
  const { node, edges, tasks, stream_events, mutations } = detail;
  const attachments = detail.attachments || [];
  const partMap = new Map(participants.map((p) => [p.id, p]));
  const nodeMap = new Map(allNodes.map((n) => [n.id, n]));

  const assignableParticipants = participants.filter(
    (p) => p.role !== "system_agent" && p.is_active
  );
  const defaultAssignee =
    assignableParticipants.find((p) => p.kind === "agent")?.id ||
    assignableParticipants[0]?.id ||
    "";

  const pendingMutations = mutations.filter(
    (m) => m.approval_status === "pending_approval"
  );

  // Left pane state
  const [pane, setPane] = useState<"work" | "stream">("work");
  const [leftTab, setLeftTab] = useState<LeftTab>("overview");
  const [proposalsExpanded, setProposalsExpanded] = useState(false);
  const [showAllProposals, setShowAllProposals] = useState(false);
  const [editingTitle, setEditingTitle] = useState(false);
  const [titleDraft, setTitleDraft] = useState(node.title);
  const [correctingId, setCorrectingId] = useState<string | null>(null);
  const [reviewNotes, setReviewNotes] = useState<Record<string, string>>({});
  const [editingMutId, setEditingMutId] = useState<string | null>(null);
  const [mutSpecDraft, setMutSpecDraft] = useState("");
  const [expandedDiffId, setExpandedDiffId] = useState<string | null>(null);
  const [addingTask, setAddingTask] = useState(false);
  const [newTaskTitle, setNewTaskTitle] = useState("");
  const [newTaskAssignee, setNewTaskAssignee] = useState(defaultAssignee);
  const [newTaskHighRisk, setNewTaskHighRisk] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [activeDeliverableTask, setActiveDeliverableTask] =
    useState<ExecutionTask | null>(null);
  const [runningAiTaskId, setRunningAiTaskId] = useState<string | null>(null);
  const [uploading, setUploading] = useState(false);
  const [dragOver, setDragOver] = useState(false);
  const [shownEventId, setShownEventId] = useState<string | null>(null);
  const [restoringMutId, setRestoringMutId] = useState<string | null>(null);

  const fileInputRef = useRef<HTMLInputElement>(null);
  const prevPendingCountRef = useRef<number>(pendingMutations.length);

  // Reset collapse state on node switch; auto-expand only when new proposals arrive live
  useEffect(() => {
    setProposalsExpanded(false);
    setShowAllProposals(false);
    prevPendingCountRef.current = pendingMutations.length;
  }, [node.id]);

  useEffect(() => {
    if (pendingMutations.length > prevPendingCountRef.current) {
      setProposalsExpanded(true);
    }
    prevPendingCountRef.current = pendingMutations.length;
  }, [pendingMutations.length]);

  // Links tab state
  const [linkTarget, setLinkTarget] = useState(
    allNodes.find((n) => n.id !== node.id)?.id || ""
  );
  const [linkType, setLinkType] =
    useState<NodeEdge["relation_type"]>("depends_on");

  // Right pane Stream & @mention autocomplete state
  const [streamFilter, setStreamFilter] = useState<StreamFilter>("all");
  const [composer, setComposer] = useState("");
  const [mentionQuery, setMentionQuery] = useState<string | null>(null);
  const [mentionIdx, setMentionIdx] = useState(0);
  const [replyingEventId, setReplyingEventId] = useState<string | null>(null);
  const [replyBody, setReplyBody] = useState("");

  const minClearance = Number(node.access_policy?.min_clearance ?? 1);
  const visibleTasks = tasks.filter((t) => t.status !== "rejected");
  const displayedProposals = showAllProposals
    ? pendingMutations
    : pendingMutations.slice(0, 3);

  const mentionCandidates =
    mentionQuery !== null
      ? participants.filter(
          (p) =>
            p.is_active &&
            (p.handle.toLowerCase().includes(mentionQuery.toLowerCase()) ||
              p.name.toLowerCase().includes(mentionQuery.toLowerCase()))
        )
      : [];

  const handleComposerChange = (val: string) => {
    setComposer(val);
    const match = val.match(/(?:^|\s)@([a-z0-9_-]*)$/i);
    if (match) {
      setMentionQuery(match[1]);
      setMentionIdx(0);
    } else {
      setMentionQuery(null);
    }
  };

  const insertMention = (handle: string) => {
    const replaced = composer.replace(/(?:^|\s)@([a-z0-9_-]*)$/i, (full) => {
      const lead = full.startsWith(" ") ? " " : "";
      return `${lead}@${handle} `;
    });
    setComposer(replaced);
    setMentionQuery(null);
  };

  const handleSendStream = async (e?: React.FormEvent) => {
    if (e) e.preventDefault();
    if (!composer.trim()) return;
    const text = composer.trim();
    setComposer("");
    setMentionQuery(null);
    await onPostMessage(text);
  };

  const handleCreateTask = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newTaskTitle.trim()) return;
    await onCreateTask({
      title: newTaskTitle.trim(),
      assignee_id: newTaskAssignee || null,
      priority: newTaskHighRisk ? "p0" : "p1",
      approval_required: newTaskHighRisk,
      risk_level: newTaskHighRisk ? "high" : "low",
    });
    setNewTaskTitle("");
    setNewTaskHighRisk(false);
    setAddingTask(false);
  };

  const handleFilesSelected = async (files: FileList | null) => {
    if (!files || files.length === 0) return;
    setUploading(true);
    try {
      for (const file of Array.from(files)) {
        await onUploadAttachment(file);
      }
    } finally {
      setUploading(false);
      if (fileInputRef.current) fileInputRef.current.value = "";
    }
  };

  const handleRunAi = async (task: ExecutionTask) => {
    setRunningAiTaskId(task.id);
    try {
      const updated = await onRunTaskWithAi(task.id);
      if (updated && updated.agent_output) {
        setActiveDeliverableTask(updated);
      }
    } finally {
      setRunningAiTaskId(null);
    }
  };

  const filteredStream = stream_events.filter((ev) => {
    if (streamFilter === "all") return true;
    if (streamFilter === "agent") {
      return (
        ev.event_type === "agent_proposal" || ev.event_type === "agent_response"
      );
    }
    if (streamFilter === "external") {
      return (
        ev.event_type === "external_email_in" ||
        ev.event_type === "external_email_out"
      );
    }
    return ev.event_type === "message" || ev.event_type === "live_room_summary";
  });

  /** Jump from the story to the message it started with. */
  const openEvent = (eventId: string) => {
    setPane("stream");
    setStreamFilter("all");
    setShownEventId(eventId);
  };

  useEffect(() => {
    if (!shownEventId) return;
    document.getElementById(`event-${shownEventId}`)?.scrollIntoView({ block: "center" });
    const timer = setTimeout(() => setShownEventId(null), 2500);
    return () => clearTimeout(timer);
  }, [shownEventId]);

  const openStep = (kind: "document" | "task", waiting: boolean) => {
    const needsYou = waiting ? document.getElementById("needs-you") : null;
    if (needsYou) needsYou.scrollIntoView({ block: "start", behavior: "smooth" });
    else setLeftTab(kind === "document" ? "spec" : "tasks");
  };

  const nextTasks = (["in_progress", "blocked", "todo"] as const)
    .flatMap((status) => visibleTasks.filter((t) => t.status === status))
    .slice(0, 3);
  const openTaskCount = visibleTasks.filter((t) => t.status !== "done").length;
  const moreTabs: { value: LeftTab; label: string; badge?: string }[] = [
    { value: "attachments", label: "Files", badge: String(attachments.length) },
    { value: "history", label: "Change history", badge: String(mutations.length) },
    { value: "links", label: "Links to other projects", badge: String(edges.length) },
  ];
  const openMoreTab = moreTabs.find((t) => t.value === leftTab);

  const renderTaskRow = (task: ExecutionTask) => {
    const assignee = task.assignee_id ? partMap.get(task.assignee_id) : undefined;
    const isProposed = task.status === "proposed";
    const isGate = task.status === "awaiting_approval";
    const isDone = task.status === "done";
    const isRunningAi = runningAiTaskId === task.id;

    return (
      <div
        key={task.id}
        className={cn(
          "group flex flex-wrap items-center justify-between gap-2 rounded-lg border px-3.5 py-2.5 text-xs transition-all",
          isProposed
            ? "border-brand-500/25 bg-brand-500/[0.05]"
            : isGate
            ? "border-amber-500/30 bg-amber-500/[0.05]"
            : "border-zinc-200/80 dark:border-white/[0.07] bg-zinc-50/50 dark:bg-white/[0.02]"
        )}
      >
        <div className="flex items-center gap-2.5 min-w-0 flex-1">
          <button
            disabled={isProposed || isGate || task.status === "rejected"}
            onClick={() =>
              onPatchTask(task.id, { status: isDone ? "todo" : "done" })
            }
            className={cn(
              "flex h-4 w-4 shrink-0 items-center justify-center rounded-md border transition-colors",
              isDone
                ? "border-emerald-500 bg-emerald-500 text-white"
                : "border-zinc-400/70 dark:border-zinc-600 hover:border-brand-500"
            )}
            title={
              isGate
                ? "Needs approval first"
                : isProposed
                ? "Approve the suggestion first"
                : isDone ? "Mark as not done" : "Mark as done"
            }
          >
            {isDone && <Check className="h-3 w-3" />}
          </button>

          <span
            className={cn(
              "truncate font-medium",
              isDone
                ? "line-through text-zinc-400"
                : "text-zinc-900 dark:text-zinc-100"
            )}
          >
            {task.title}
          </span>

          {isProposed && <Badge tone="indigo">Suggested</Badge>}
          {isGate && (
            <Badge tone="amber">
              <ShieldAlert className="h-2.5 w-2.5" /> Needs approval
            </Badge>
          )}
          {task.risk_level === "high" && !isGate && (
            <Badge tone="rose">High risk</Badge>
          )}
        </div>

        <div className="flex items-center gap-1.5 shrink-0">
          {assignee && (
            <div className="flex items-center gap-1 rounded-full border border-zinc-200/80 dark:border-white/[0.08] bg-surface-1 px-2 py-0.5 text-[11px]">
              <ParticipantAvatar participant={assignee} size="xs" />
              <span className="text-zinc-700 dark:text-zinc-300">
                @{assignee.handle}
              </span>
            </div>
          )}

          {task.agent_output && (
            <Button
              size="xs"
              variant="secondary"
              onClick={() => setActiveDeliverableTask(task)}
            >
              <FileText className="h-3 w-3 text-emerald-500" />
              Result
            </Button>
          )}

          {!isProposed && !isGate && task.status !== "rejected" && (
            <Button
              size="xs"
              variant="ghost"
              disabled={isRunningAi}
              onClick={() => handleRunAi(task)}
              title="An AI agent does this task and shows you the result"
            >
              <Bot className="h-3 w-3 text-brand-400" />
              {isRunningAi ? "Working…" : "Let AI do it"}
            </Button>
          )}

          {isGate && (
            <Button
              size="xs"
              variant="secondary"
              onClick={() => {
                // Approving happens next to the reason and the result, in the overview.
                setLeftTab("overview");
                requestAnimationFrame(() =>
                  document.getElementById("needs-you")?.scrollIntoView({ block: "start" })
                );
              }}
            >
              Review
            </Button>
          )}

          {!isProposed && !isGate && task.status !== "rejected" && (
            <select
              value={task.status}
              onChange={(e) => onPatchTask(task.id, { status: e.target.value })}
              className="rounded-lg border border-zinc-200/80 dark:border-white/[0.08] bg-surface-1 px-2 py-1 text-[11px] text-zinc-700 dark:text-zinc-300 focus:outline-hidden"
            >
              <option value="todo">Not started</option>
              <option value="in_progress">In progress</option>
              <option value="blocked">Blocked</option>
              <option value="done">Done</option>
            </select>
          )}

          <button
            onClick={() => onDeleteTask(task.id)}
            className="opacity-0 group-hover:opacity-100 rounded-md p-1 text-zinc-400 hover:text-rose-500 transition-opacity"
            title="Delete task"
          >
            <Trash2 className="h-3 w-3" />
          </button>
        </div>
      </div>
    );
  };

  const renderStreamEvent = (ev: StreamEvent) => {
    const author = ev.author_id ? partMap.get(ev.author_id) : undefined;
    const isProposal = ev.event_type === "agent_proposal";
    const isAgentResp = ev.event_type === "agent_response";
    const isEmailIn = ev.event_type === "external_email_in";
    const isEmailOut = ev.event_type === "external_email_out";
    const isRoomSum = ev.event_type === "live_room_summary";
    const isPlainMessage = ev.event_type === "message";
    const senderEmail = String(ev.metadata_json?.external_from || "");
    const emailSubject = String(ev.metadata_json?.subject || "Update");

    const wrapperClass = isProposal
      ? "rounded-xl border border-brand-500/20 bg-brand-500/[0.06] p-3.5"
      : isEmailIn
      ? "rounded-xl border border-amber-500/20 bg-amber-500/[0.06] p-3.5"
      : isEmailOut
      ? "rounded-xl border border-sky-500/20 bg-sky-500/[0.06] p-3.5"
      : isRoomSum
      ? "rounded-xl border border-emerald-500/20 bg-emerald-500/[0.06] p-3.5"
      : isAgentResp
      ? "rounded-xl bg-zinc-900/[0.03] dark:bg-white/[0.035] border border-zinc-200/70 dark:border-white/[0.06] p-3.5"
      : "rounded-lg px-3 py-2.5 hover:bg-zinc-900/[0.025] dark:hover:bg-white/[0.025]";

    return (
      <div
        key={ev.id}
        id={`event-${ev.id}`}
        className={cn(
          "group text-xs space-y-1.5 transition-colors",
          wrapperClass,
          shownEventId === ev.id && "ring-2 ring-brand-500"
        )}
      >
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2 min-w-0">
            <ParticipantAvatar participant={author} size="xs" />
            <span className="font-semibold text-zinc-950 dark:text-zinc-100 truncate">
              {author?.name || "System"}
            </span>
            {author?.kind === "agent" && (
              <Badge tone="purple">
                <Bot className="h-2.5 w-2.5" /> AI
              </Badge>
            )}
            {isEmailIn && <Badge tone="amber">Email received</Badge>}
            {isEmailOut && <Badge tone="cyan">Email sent</Badge>}
            {isRoomSum && (
              <Badge tone="emerald">
                <Video className="h-2.5 w-2.5" /> Meeting recap
              </Badge>
            )}
          </div>
          <div className="flex items-center gap-2 shrink-0">
            {isPlainMessage && !ev.content.includes("@synthesizer") && (
              <button
                type="button"
                disabled={busyAction === "stream"}
                onClick={() => onPostMessage(`@synthesizer ${ev.content}`)}
                className="opacity-0 group-hover:opacity-100 inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10.5px] font-medium text-brand-500 dark:text-brand-400 hover:bg-brand-500/10 transition-opacity"
                title="Ask AI to turn this message into a suggested update"
              >
                <Bot className="h-2.5 w-2.5" /> Suggest an update
              </button>
            )}
            <span className="text-[10.5px] text-zinc-400">
              {formatRelativeTime(ev.created_at)}
            </span>
          </div>
        </div>

        <div className="prose prose-sm dark:prose-invert max-w-none pl-7 text-[12.5px] leading-relaxed text-zinc-700 dark:text-zinc-300">
          <ReactMarkdown remarkPlugins={[remarkGfm]}>{ev.content.replace(/\n• /g, "\n- ")}</ReactMarkdown>
        </div>

        {isEmailIn && senderEmail && (
          <div className="pt-1 pl-7">
            {replyingEventId === ev.id ? (
              <div className="space-y-2 rounded-lg border border-zinc-200/80 dark:border-white/[0.08] bg-surface-1 p-3">
                <div className="text-[11px] text-zinc-500">
                  Reply by email to{" "}
                  <span className="font-mono text-zinc-800 dark:text-zinc-200">
                    {senderEmail}
                  </span>
                </div>
                <textarea
                  rows={2}
                  value={replyBody}
                  onChange={(e) => setReplyBody(e.target.value)}
                  placeholder="Write your reply..."
                  className="w-full rounded-lg border border-zinc-200/80 dark:border-white/[0.08] bg-surface-0 p-2 text-xs text-zinc-900 dark:text-zinc-100 focus:outline-hidden"
                />
                <div className="flex justify-end gap-1.5">
                  <Button
                    size="xs"
                    variant="ghost"
                    onClick={() => setReplyingEventId(null)}
                  >
                    Cancel
                  </Button>
                  <Button
                    size="xs"
                    variant="primary"
                    onClick={async () => {
                      if (!replyBody.trim()) return;
                      await onSendOutboundReply({
                        external_to: senderEmail,
                        subject: `Re: ${emailSubject}`,
                        body: replyBody.trim(),
                        in_reply_to_event_id: ev.id,
                      });
                      setReplyBody("");
                      setReplyingEventId(null);
                    }}
                  >
                    <Send className="h-3 w-3" /> Send Reply
                  </Button>
                </div>
              </div>
            ) : (
              <Button
                size="xs"
                variant="secondary"
                onClick={() => setReplyingEventId(ev.id)}
              >
                <Reply className="h-3 w-3" /> Reply to {senderEmail}
              </Button>
            )}
          </div>
        )}
      </div>
    );
  };

  return (
    <div className="flex h-full flex-col lg:grid lg:grid-cols-12 overflow-hidden">
      {/* Below `lg` the document and the stream take turns. */}
      <div className="flex shrink-0 gap-1 border-b border-zinc-200/70 dark:border-white/[0.06] px-3 py-1.5 lg:hidden">
        {(["work", "stream"] as const).map((key) => (
          <button
            key={key}
            type="button"
            aria-pressed={pane === key}
            onClick={() => setPane(key)}
            className={cn(
              "flex-1 rounded-md px-3 py-1.5 text-xs font-medium",
              pane === key
                ? "bg-zinc-900/[0.07] dark:bg-white/[0.09] text-zinc-950 dark:text-white"
                : "text-zinc-500"
            )}
          >
            {key === "work" ? "Project" : "Conversation"}
          </button>
        ))}
      </div>
      <input
        ref={fileInputRef}
        type="file"
        multiple
        className="hidden"
        onChange={(e) => handleFilesSelected(e.target.files)}
      />

      {/* LEFT PANE (7 cols): Document-first Workspace */}
      <div className={cn("min-h-0 flex-1 lg:col-span-7 flex-col overflow-y-auto border-zinc-200/70 dark:border-white/[0.06] px-4 py-4 lg:border-r lg:px-8 lg:py-6 space-y-5 lg:flex", pane === "work" ? "flex" : "hidden")}>
        <div className="space-y-3 border-b border-zinc-200/70 dark:border-white/[0.06]">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-2">
              <Badge tone="indigo" className="">
                <span className="capitalize">{node.node_type}</span>
              </Badge>
              {minClearance > 1 && (
                <Badge tone="amber">
                  <Lock className="h-2.5 w-2.5" /> {clearanceLabel(minClearance)} only
                </Badge>
              )}
            </div>

            <div className="flex items-center gap-1.5">
              <Dropdown
                value={node.status}
                onSelect={(val) =>
                  onPatchNode({
                    status: val as NodeStatus,
                    rationale: "Changed the status",
                  })
                }
                widthClass="w-36"
                items={[
                  { value: "active", label: "Active" },
                  { value: "review", label: "In review" },
                  { value: "blocked", label: "Blocked" },
                  { value: "completed", label: "Completed" },
                ]}
              />
              <Dropdown
                value={node.priority}
                onSelect={(val) =>
                  onPatchNode({
                    priority: val as Priority,
                    rationale: "Changed the priority",
                  })
                }
                widthClass="w-32"
                items={[
                  { value: "p0", label: "Urgent" },
                  { value: "p1", label: "High priority" },
                  { value: "p2", label: "Normal priority" },
                  { value: "p3", label: "Low priority" },
                ]}
              />
              {confirmDelete ? (
                <div className="flex items-center gap-1">
                  <Button size="xs" variant="danger" onClick={onDeleteNode}>
                    Delete this project
                  </Button>
                  <Button
                    size="xs"
                    variant="ghost"
                    onClick={() => setConfirmDelete(false)}
                  >
                    Cancel
                  </Button>
                </div>
              ) : (
                <Dropdown
                  value=""
                  ariaLabel="More actions for this project"
                  align="right"
                  widthClass="w-44"
                  triggerClass="rounded-md p-1.5 text-zinc-500 hover:bg-zinc-900/[0.05] dark:hover:bg-white/[0.06]"
                  trigger={<MoreHorizontal className="h-4 w-4" />}
                  onSelect={(action) => {
                    if (action === "delete") setConfirmDelete(true);
                    else {
                      setTitleDraft(node.title);
                      setEditingTitle(true);
                    }
                  }}
                  items={[
                    { value: "rename", label: "Rename" },
                    { value: "delete", label: "Delete…" },
                  ]}
                />
              )}
            </div>
          </div>

          {editingTitle ? (
            <form
              onSubmit={async (e) => {
                e.preventDefault();
                if (titleDraft.trim() && titleDraft.trim() !== node.title) {
                  await onPatchNode({
                    title: titleDraft.trim(),
                    rationale: "Renamed the project",
                  });
                }
                setEditingTitle(false);
              }}
              className="flex items-center gap-2"
            >
              <input
                autoFocus
                value={titleDraft}
                onChange={(e) => setTitleDraft(e.target.value)}
                className="flex-1 rounded-lg border border-brand-500/60 bg-surface-0 px-3 py-1.5 text-xl font-semibold text-zinc-950 dark:text-white focus:outline-hidden"
              />
              <Button type="submit" size="xs" variant="primary">
                Save
              </Button>
              <Button
                type="button"
                size="xs"
                variant="ghost"
                onClick={() => {
                  setTitleDraft(node.title);
                  setEditingTitle(false);
                }}
              >
                Cancel
              </Button>
            </form>
          ) : (
            <h2
              onClick={() => {
                setTitleDraft(node.title);
                setEditingTitle(true);
              }}
              className="text-2xl font-semibold tracking-tight text-zinc-950 dark:text-zinc-50 cursor-text hover:text-brand-500 dark:hover:text-brand-400 transition-colors"
              title="Click to rename"
            >
              {node.title}
            </h2>
          )}

          {/* Crisp Underline Navigation */}
          <div className="flex flex-wrap items-center gap-4 sm:gap-5 pt-1 -mb-px">
            {(
              [
                ["overview", "Overview", Compass],
                ["spec", "Document", FileText],
                ["tasks", openTaskCount ? `Tasks (${openTaskCount})` : "Tasks", CheckSquare],
              ] as [LeftTab, string, React.ComponentType<{ className?: string }>][]
            ).map(([key, label, Icon]) => {
              const active = leftTab === key;
              return (
                <button
                  key={key}
                  onClick={() => setLeftTab(key)}
                  className={cn(
                    "inline-flex items-center gap-1.5 border-b-2 pb-2.5 text-[13px] font-medium transition-colors",
                    active
                      ? "border-brand-500 text-zinc-950 dark:text-white"
                      : "border-transparent text-zinc-500 hover:text-zinc-900 dark:hover:text-zinc-200"
                  )}
                >
                  <Icon className="hidden h-3.5 w-3.5 sm:block" />
                  {label}
                </button>
              );
            })}
            <Dropdown
              value={leftTab}
              ariaLabel="More about this project"
              widthClass="w-56"
              triggerClass={cn(
                "inline-flex items-center gap-1 border-b-2 pb-2.5 text-[13px] font-medium transition-colors",
                openMoreTab
                  ? "border-brand-500 text-zinc-950 dark:text-white"
                  : "border-transparent text-zinc-500 hover:text-zinc-900 dark:hover:text-zinc-200"
              )}
              trigger={
                <>
                  {openMoreTab?.label ?? "More"} <ChevronDown className="h-3.5 w-3.5" />
                </>
              }
              onSelect={(tab) => setLeftTab(tab as LeftTab)}
              items={moreTabs}
            />
          </div>
        </div>

        {/* Overview: where it stands, what needs you, what is next, and why. Kept mounted so the
            catch-up brief is not fetched again (it would come back empty once seen). */}
        <div className={cn("space-y-7 pb-6", leftTab !== "overview" && "hidden")}>
          {node.state_summary && (
            <p className="max-w-[68ch] text-[15px] leading-relaxed text-zinc-800 dark:text-zinc-200">
              {node.state_summary}
            </p>
          )}

          {topSlot}

          {nextTasks.length > 0 && (
            <section aria-labelledby="next-heading">
              <div className="mb-2 flex items-baseline justify-between gap-3">
                <h3 id="next-heading" className="text-[14px] font-semibold text-zinc-950 dark:text-zinc-100">
                  Happening next
                </h3>
                <button
                  type="button"
                  onClick={() => setLeftTab("tasks")}
                  className="text-[12.5px] font-medium text-brand-600 dark:text-brand-400 hover:underline"
                >
                  All tasks
                </button>
              </div>
              <ul className="space-y-2">
                {nextTasks.map((t) => {
                  const assignee = t.assignee_id ? partMap.get(t.assignee_id) : undefined;
                  return (
                    <li key={t.id} className="flex items-start gap-2.5">
                      {assignee ? (
                        <ParticipantAvatar participant={assignee} size="xs" />
                      ) : (
                        <span aria-hidden className="h-5 w-5 shrink-0 rounded-full border border-dashed border-zinc-400/70" />
                      )}
                      <span className="min-w-0 text-[13px] leading-snug text-zinc-800 dark:text-zinc-200">
                        {t.title}
                        <span
                          className={cn(
                            "block text-[12px]",
                            t.status === "blocked" ? "text-rose-700 dark:text-rose-300" : "text-zinc-500"
                          )}
                        >
                          {assignee?.name ?? "Nobody assigned"} · {taskStatusWords(t.status)}
                        </span>
                      </span>
                    </li>
                  );
                })}
              </ul>
            </section>
          )}

          <section aria-labelledby="story-heading">
            <h3 id="story-heading" className="mb-3 text-[14px] font-semibold text-zinc-950 dark:text-zinc-100">
              How we got here
            </h3>
            <ProjectStory stories={stories} onOpenEvent={openEvent} onOpenStep={openStep} />
          </section>
        </div>

        {/* TAB 1: Document-First Living Spec */}
        {leftTab === "spec" && (
          <div className="space-y-4">
            {/* Collapsible AI Proposals Banner (keeps Living Spec front & center!) */}
            {pendingMutations.length > 0 && (
              <div className="rounded-xl border border-brand-500/25 bg-brand-500/[0.05] overflow-hidden">
                <div className="flex items-center justify-between px-4 py-2.5">
                  <div className="flex items-center gap-2 text-xs font-medium text-zinc-900 dark:text-zinc-100">
                    <Bot className="h-4 w-4 text-brand-400" />
                    <span>
                      {count(pendingMutations.length, "suggested change")} waiting for approval
                    </span>
                  </div>
                  <Button
                    size="xs"
                    variant="secondary"
                    onClick={() => setProposalsExpanded((v) => !v)}
                  >
                    {proposalsExpanded ? (
                      <>
                        Hide <ChevronUp className="h-3 w-3" />
                      </>
                    ) : (
                      <>
                        Review <ChevronDown className="h-3 w-3" />
                      </>
                    )}
                  </Button>
                </div>

                {proposalsExpanded && (
                  <div className="border-t border-brand-500/20 p-3.5 space-y-2.5">
                    {displayedProposals.map((mut) => (
                      <div
                        key={mut.id}
                        className="rounded-lg border border-zinc-200/80 dark:border-white/[0.08] bg-surface-1 p-3.5 space-y-2.5"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="min-w-0">
                            <div className="flex items-center gap-2">
                              <GitCommit className="h-3.5 w-3.5 text-brand-400 shrink-0" />
                              <span className="text-xs font-semibold text-zinc-950 dark:text-zinc-100">
                                {mut.title}
                              </span>
                              <Badge tone="neutral">
                                {mut.target_type === "execution_task" ? "Task" : "Document"}
                              </Badge>
                            </div>
                            <p className="mt-0.5 text-[11px] text-zinc-500">
                              {mut.rationale}
                            </p>
                          </div>

                          <div className="flex items-center gap-1.5 shrink-0">
                            {mut.target_type === "living_spec" && (
                              <Button
                                size="xs"
                                variant="secondary"
                                onClick={() => {
                                  if (editingMutId === mut.id) {
                                    setEditingMutId(null);
                                  } else {
                                    setEditingMutId(mut.id);
                                    setMutSpecDraft(
                                      String(
                                        mut.after_state?.living_spec ||
                                          node.living_spec
                                      )
                                    );
                                  }
                                }}
                              >
                                <Edit3 className="h-3 w-3" />
                                {editingMutId === mut.id
                                  ? "Cancel"
                                  : "Edit first"}
                              </Button>
                            )}
                            <Button
                              size="xs"
                              variant="emerald"
                              disabled={busyAction === mut.id}
                              onClick={() => onApproveMutation(mut.id, undefined, reviewNotes[mut.id]?.trim() || undefined)}
                            >
                              <Check className="h-3 w-3" /> Approve
                            </Button>
                            <Button
                              size="xs"
                              variant="danger"
                              disabled={busyAction === mut.id}
                              onClick={() => onRejectMutation(mut.id, reviewNotes[mut.id]?.trim() || undefined)}
                            >
                              <X className="h-3 w-3" /> Decline
                            </Button>
                          </div>
                        </div>

                        {editingMutId === mut.id ? (
                          <div className="space-y-2">
                            <textarea
                              rows={8}
                              value={mutSpecDraft}
                              onChange={(e) => setMutSpecDraft(e.target.value)}
                              className="w-full rounded-lg border border-brand-500/50 bg-surface-0 p-3 font-mono text-[11.5px] text-zinc-900 dark:text-zinc-100 focus:outline-hidden"
                            />
                            <div className="flex justify-end">
                              <Button
                                size="xs"
                                variant="emerald"
                                onClick={async () => {
                                  await onApproveMutation(mut.id, {
                                    living_spec: mutSpecDraft,
                                  });
                                  setEditingMutId(null);
                                }}
                              >
                                <Save className="h-3 w-3" /> Save and approve
                              </Button>
                            </div>
                          </div>
                        ) : (
                          <DiffViewer
                            diff={mut.diff_unified}
                            maxHeight="max-h-44"
                          />
                        )}
                        {editingMutId !== mut.id && (
                          <ReviewNote
                            about={mut.title}
                            value={reviewNotes[mut.id] ?? ""}
                            onChange={(text) => setReviewNotes((prev) => ({ ...prev, [mut.id]: text }))}
                            onSendBack={() => onRejectMutation(mut.id, reviewNotes[mut.id].trim(), true)}
                          />
                        )}
                      </div>
                    ))}

                    {pendingMutations.length > 3 && (
                      <div className="text-center pt-1">
                        <button
                          type="button"
                          onClick={() => setShowAllProposals((v) => !v)}
                          className="text-[11px] font-medium text-brand-400 hover:underline"
                        >
                          {showAllProposals
                            ? "Show fewer"
                            : `Show all ${pendingMutations.length}`}
                        </button>
                      </div>
                    )}
                  </div>
                )}
              </div>
            )}

            {/* TipTap WYSIWYG Living Spec Editor */}
            <RichSpecEditor
              nodeId={node.id}
              markdown={node.living_spec}
              specVersion={node.spec_version}
              onCommit={async (nextMarkdown, base) => {
                await onPatchNode({
                  living_spec: nextMarkdown,
                  base_spec: base.markdown,
                  base_spec_version: base.version,
                  rationale: "Edited the document",
                });
              }}
              onDraftWithAi={onDraftSpec}
            />
          </div>
        )}

        {/* TAB 2: Execution Tasks */}
        {leftTab === "tasks" && (
          <section className="rounded-xl border border-zinc-200/80 dark:border-white/[0.07] bg-zinc-50/40 dark:bg-white/[0.015] p-5 space-y-3.5">
            <div className="flex items-center justify-between">
              <h3 className="text-xs font-semibold text-zinc-900 dark:text-zinc-100">
                Tasks
              </h3>
              <Button
                size="xs"
                variant="secondary"
                onClick={() => setAddingTask(!addingTask)}
              >
                <Plus className="h-3 w-3" /> Add task
              </Button>
            </div>

            {addingTask && (
              <form
                onSubmit={handleCreateTask}
                className="flex flex-wrap items-center gap-2 rounded-lg border border-zinc-200/80 dark:border-white/[0.08] bg-surface-1 p-3 text-xs"
              >
                <input
                  autoFocus
                  value={newTaskTitle}
                  onChange={(e) => setNewTaskTitle(e.target.value)}
                  placeholder="Task title..."
                  className="flex-1 min-w-[200px] bg-transparent px-2 text-zinc-900 dark:text-zinc-100 focus:outline-hidden"
                />
                <select
                  value={newTaskAssignee}
                  onChange={(e) => setNewTaskAssignee(e.target.value)}
                  className="rounded-lg border border-zinc-200/80 dark:border-white/[0.08] bg-surface-0 px-2 py-1 text-[11px] text-zinc-800 dark:text-zinc-200"
                >
                  <option value="">Unassigned</option>
                  {assignableParticipants.map((p) => (
                    <option key={p.id} value={p.id}>
                      @{p.handle} ({p.kind})
                    </option>
                  ))}
                </select>
                <label className="flex items-center gap-1.5 text-[11px] text-zinc-600 dark:text-zinc-300">
                  <input
                    type="checkbox"
                    checked={newTaskHighRisk}
                    onChange={(e) => setNewTaskHighRisk(e.target.checked)}
                  />
                  Needs approval first
                </label>
                <Button type="submit" size="xs" variant="primary">
                  Create
                </Button>
              </form>
            )}

            {visibleTasks.length === 0 ? (
              <div className="rounded-lg border border-dashed border-zinc-300/70 dark:border-white/[0.1] py-8 text-center text-xs text-zinc-500">
                No tasks yet. Add one, or write what has to happen in the conversation and AI will suggest it.
              </div>
            ) : (
              <div className="space-y-2">{visibleTasks.map(renderTaskRow)}</div>
            )}
          </section>
        )}

        {/* TAB 3: File Attachments */}
        {leftTab === "attachments" && (
          <div className="space-y-4">
            <div
              onDragOver={(e) => {
                e.preventDefault();
                setDragOver(true);
              }}
              onDragLeave={() => setDragOver(false)}
              onDrop={async (e) => {
                e.preventDefault();
                setDragOver(false);
                await handleFilesSelected(e.dataTransfer.files);
              }}
              className={cn(
                "flex flex-col items-center justify-center rounded-xl border border-dashed p-7 text-center transition-colors",
                dragOver
                  ? "border-brand-500 bg-brand-500/10"
                  : "border-zinc-300/80 dark:border-white/[0.1] bg-zinc-50/40 dark:bg-white/[0.015]"
              )}
            >
              <Upload className="h-5 w-5 text-zinc-400 mb-2" />
              <p className="text-xs font-medium text-zinc-800 dark:text-zinc-200">
                Drop files here
              </p>
              <p className="mt-0.5 text-[11px] text-zinc-500">
                AI can read text and Markdown files when it drafts or answers questions.
              </p>
              <Button
                type="button"
                size="xs"
                variant="secondary"
                disabled={uploading}
                onClick={() => fileInputRef.current?.click()}
                className="mt-3"
              >
                <Paperclip className="h-3 w-3" />
                {uploading ? "Uploading..." : "Choose File"}
              </Button>
            </div>

            {attachments.length === 0 ? (
              <div className="rounded-xl border border-zinc-200/80 dark:border-white/[0.07] bg-zinc-50/40 dark:bg-white/[0.015] py-8 text-center text-xs text-zinc-500">
                No files yet.
              </div>
            ) : (
              <div className="space-y-2.5">
                {attachments.map((att) => {
                  const uploader = att.uploaded_by_id
                    ? partMap.get(att.uploaded_by_id)
                    : undefined;
                  return (
                    <div
                      key={att.id}
                      className="rounded-xl border border-zinc-200/80 dark:border-white/[0.07] bg-zinc-50/50 dark:bg-white/[0.02] p-4 text-xs space-y-2"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex items-center gap-2 min-w-0">
                          <Paperclip className="h-3.5 w-3.5 text-brand-400 shrink-0" />
                          <span className="font-medium text-zinc-900 dark:text-zinc-100 truncate">
                            {att.filename}
                          </span>
                          <Badge tone="neutral" className="font-mono shrink-0">
                            {formatBytes(att.size_bytes)}
                          </Badge>
                        </div>
                        <div className="flex items-center gap-1.5 shrink-0">
                          <Button
                            size="xs"
                            variant="secondary"
                            onClick={() => onDownloadAttachment(att)}
                          >
                            <Download className="h-3 w-3" /> Download
                          </Button>
                          <button
                            onClick={() => onDeleteAttachment(att.id)}
                            className="rounded-md p-1 text-zinc-400 hover:text-rose-500"
                            title="Delete attachment"
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                          </button>
                        </div>
                      </div>
                      <div className="text-[11px] text-zinc-500">
                        Uploaded by {uploader?.name || "member"} ·{" "}
                        {formatRelativeTime(att.created_at)}
                      </div>
                      {att.extracted_text && (
                        <pre className="max-h-24 overflow-y-auto rounded-lg border border-zinc-200/70 dark:border-white/[0.06] bg-surface-0 p-2.5 font-mono text-[10.5px] text-zinc-600 dark:text-zinc-400 whitespace-pre-wrap">
                          {att.extracted_text.slice(0, 600)}
                          {att.extracted_text.length > 600 ? "\n..." : ""}
                        </pre>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        )}

        {/* TAB 4: Immutable Provenance History + Version Restore */}
        {leftTab === "history" && (
          <div className="rounded-xl border border-zinc-200/80 dark:border-white/[0.07] bg-zinc-50/40 dark:bg-white/[0.015] divide-y divide-zinc-200/70 dark:divide-white/[0.06] overflow-hidden">
            {mutations.length === 0 ? (
              <div className="p-8 text-center text-xs text-zinc-500">
                Nothing has changed yet.
              </div>
            ) : (
              mutations.map((m: StateMutationLog) => {
                const actor = m.actor_id ? partMap.get(m.actor_id) : undefined;
                const reviewer = m.reviewed_by_id
                  ? partMap.get(m.reviewed_by_id)
                  : undefined;
                const isExpanded = expandedDiffId === m.id;
                const canRestore =
                  m.target_type === "living_spec" &&
                  m.approval_status !== "pending_approval" &&
                  Boolean(
                    m.after_state?.living_spec || m.before_state?.living_spec
                  );

                return (
                  <div key={m.id} className="p-4 text-xs space-y-2">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex items-center gap-2 min-w-0">
                        <ParticipantAvatar participant={actor} size="xs" />
                        <span className="font-medium text-zinc-900 dark:text-zinc-100">
                          {m.title}
                        </span>
                        <Badge
                          tone={
                            m.approval_status === "approved" ||
                            m.approval_status === "auto_applied"
                              ? "emerald"
                              : m.approval_status === "rejected"
                              ? "rose"
                              : "amber"
                          }
                        >
                          {MUTATION_WORDS[m.approval_status] ?? m.approval_status}
                        </Badge>
                      </div>
                      <div className="flex items-center gap-2 text-[10.5px] text-zinc-500">
                        {reviewer && <span>by {reviewer.name}</span>}
                        <span>{formatRelativeTime(m.created_at)}</span>
                        {m.diff_unified && (
                          <button
                            onClick={() =>
                              setExpandedDiffId(isExpanded ? null : m.id)
                            }
                            className="text-brand-500 dark:text-brand-400 hover:underline font-medium"
                          >
                            {isExpanded ? "Hide" : "What changed"}
                          </button>
                        )}
                        {m.target_type === "living_spec" && m.approval_status === "approved" && (
                          <button
                            onClick={() => setCorrectingId(correctingId === m.id ? null : m.id)}
                            aria-expanded={correctingId === m.id}
                            className="text-brand-500 dark:text-brand-400 hover:underline font-medium"
                          >
                            Needs a correction
                          </button>
                        )}
                        {canRestore && (
                          <button
                            disabled={restoringMutId === m.id}
                            onClick={async () => {
                              setRestoringMutId(m.id);
                              try {
                                await onRestoreMutation(m.id);
                              } finally {
                                setRestoringMutId(null);
                              }
                            }}
                            className="inline-flex items-center gap-1 rounded-lg border border-zinc-200/80 dark:border-white/[0.08] bg-surface-1 px-2 py-0.5 text-[10.5px] font-medium text-zinc-700 dark:text-zinc-300 hover:border-brand-500/50 hover:text-brand-400"
                          >
                            <RotateCcw className="h-2.5 w-2.5" />
                            {restoringMutId === m.id ? "Restoring…" : "Go back to this"}
                          </button>
                        )}
                      </div>
                    </div>
                    {correctingId === m.id && (
                      <form
                        className="flex flex-wrap items-end gap-2"
                        onSubmit={async (e) => {
                          e.preventDefault();
                          await onRejectMutation(m.id, reviewNotes[m.id].trim(), true);
                          setCorrectingId(null);
                          setReviewNotes((prev) => ({ ...prev, [m.id]: "" }));
                        }}
                      >
                        <textarea
                          autoFocus
                          rows={2}
                          maxLength={2000}
                          value={reviewNotes[m.id] ?? ""}
                          onChange={(e) => setReviewNotes((prev) => ({ ...prev, [m.id]: e.target.value }))}
                          aria-label={`What is wrong: ${m.title}`}
                          placeholder="What is wrong, and what should it be?"
                          className="min-w-[220px] flex-1 resize-none rounded-lg border border-zinc-200 bg-surface-1 px-2.5 py-1.5 text-[13px] leading-relaxed text-zinc-900 placeholder:text-zinc-500 focus:border-brand-500/50 focus:outline-hidden dark:border-white/[0.1] dark:text-zinc-100"
                        />
                        <Button size="xs" variant="primary" type="submit" disabled={busyAction === m.id || !reviewNotes[m.id]?.trim()}>
                          Create task
                        </Button>
                        <p className="w-full text-[12px] text-zinc-500">
                          The person behind this decision gets the task. The document stays as it is until the correction is approved.
                        </p>
                      </form>
                    )}
                    {isExpanded && m.diff_unified && (
                      <>
                        <DiffViewer diff={m.diff_unified} maxHeight="max-h-44" />
                        <div className="flex flex-wrap items-center gap-2 font-mono text-[10px] text-zinc-400">
                          <span>id:{m.id}</span>
                          {m.source_event_id && (
                            <span>source_event:{m.source_event_id}</span>
                          )}
                          {m.source_live_room_id && (
                            <span>source_room:{m.source_live_room_id}</span>
                          )}
                        </div>
                      </>
                    )}
                  </div>
                );
              })
            )}
          </div>
        )}

        {/* TAB 5: Graph Links */}
        {leftTab === "links" && (
          <div className="space-y-4">
            {allNodes.filter((n) => n.id !== node.id).length > 0 && (
              <form
                onSubmit={async (e) => {
                  e.preventDefault();
                  if (!linkTarget || linkTarget === node.id) return;
                  await onCreateEdge(linkTarget, linkType);
                }}
                className="flex flex-wrap items-center gap-2 rounded-xl border border-zinc-200/80 dark:border-white/[0.08] bg-zinc-50/40 dark:bg-white/[0.02] p-3.5 text-xs"
              >
                <span className="font-medium text-zinc-600 dark:text-zinc-300">
                  This project
                </span>
                <select
                  value={linkType}
                  onChange={(e) =>
                    setLinkType(e.target.value as NodeEdge["relation_type"])
                  }
                  aria-label="How they are linked"
                  className="rounded-lg border border-zinc-200/80 dark:border-white/[0.08] bg-surface-1 px-2.5 py-1.5 text-zinc-900 dark:text-zinc-100"
                >
                  <option value="blocks">blocks</option>
                  <option value="depends_on">depends on</option>
                  <option value="informs">informs</option>
                  <option value="relates_to">is related to</option>
                </select>
                <select
                  value={linkTarget}
                  onChange={(e) => setLinkTarget(e.target.value)}
                  className="flex-1 rounded-lg border border-zinc-200/80 dark:border-white/[0.08] bg-surface-1 px-2.5 py-1.5 text-zinc-900 dark:text-zinc-100"
                >
                  {allNodes
                    .filter((n) => n.id !== node.id)
                    .map((n) => (
                      <option key={n.id} value={n.id}>
                        {n.title}
                      </option>
                    ))}
                </select>
                <Button type="submit" size="sm" variant="primary">
                  <Plus className="h-3.5 w-3.5" /> Add link
                </Button>
              </form>
            )}

            <div className="space-y-2">
              {edges.length === 0 ? (
                <div className="rounded-xl border border-dashed border-zinc-300/70 dark:border-white/[0.1] p-6 text-center text-xs text-zinc-500">
                  Not linked to other projects yet.
                </div>
              ) : (
                edges.map((edge) => {
                  const isOutgoing = edge.source_node_id === node.id;
                  const otherId = isOutgoing
                    ? edge.target_node_id
                    : edge.source_node_id;
                  const other = nodeMap.get(otherId);
                  if (!other) return null;
                  return (
                    <div
                      key={edge.id}
                      className="flex items-center justify-between gap-3 rounded-lg border border-zinc-200/80 dark:border-white/[0.07] bg-zinc-50/40 dark:bg-white/[0.02] px-4 py-2.5 text-xs"
                    >
                      <button
                        onClick={() => onOpenNode(other.id)}
                        className="flex items-center gap-2 text-zinc-800 dark:text-zinc-200 hover:text-brand-400 min-w-0"
                      >
                        <Badge
                          tone={
                            edge.relation_type === "blocks" ? "rose" : "indigo"
                          }
                          className="font-mono"
                        >
                          {relationWords(edge.relation_type, isOutgoing)}
                        </Badge>
                        <ArrowRight className="h-3 w-3 text-zinc-400 shrink-0" />
                        <span className="truncate font-medium">
                          {other.title}
                        </span>
                      </button>
                      <button
                        onClick={() => onDeleteEdge(edge.id)}
                        className="rounded-md p-1 text-zinc-400 hover:text-rose-500"
                        title="Remove link"
                        aria-label={`Remove link to ${other.title}`}
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  );
                })
              )}
            </div>
          </div>
        )}
      </div>

      {/* RIGHT PANE (5 cols): Flat Airy Stream + Glass Composer */}
      <div className={cn("min-h-0 flex-1 lg:col-span-5 flex-col overflow-hidden bg-zinc-50/40 dark:bg-surface-0/50 lg:flex", pane === "stream" ? "flex" : "hidden")}>
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-zinc-200/70 dark:border-white/[0.06] px-5 py-3">
          <div>
            <h3 className="text-xs font-semibold text-zinc-950 dark:text-zinc-100">
              Conversation
            </h3>
            <p className="text-[11px] text-zinc-500">
              AI suggests updates from what you write. Nothing changes until someone approves.
            </p>
          </div>
          {stream_events.length > 5 && (
          <div className="flex items-center gap-0.5 rounded-full bg-zinc-900/[0.05] dark:bg-white/[0.05] p-0.5">
            {(
              [
                ["all", "All"],
                ["message", "Team"],
                ["agent", "AI"],
                ["external", "Email"],
              ] as [StreamFilter, string][]
            ).map(([key, label]) => (
              <button
                key={key}
                onClick={() => setStreamFilter(key)}
                className={cn(
                  "rounded-full px-2.5 py-0.5 text-[11px] font-medium transition-colors",
                  streamFilter === key
                    ? "bg-white dark:bg-white/[0.1] text-zinc-950 dark:text-white shadow-xs"
                    : "text-zinc-500 hover:text-zinc-800 dark:hover:text-zinc-200"
                )}
              >
                {label}
              </button>
            ))}
          </div>
          )}
        </div>

        {/* Stream Timeline */}
        <div className="flex-1 overflow-y-auto px-4 py-4 space-y-2.5">
          {filteredStream.length === 0 ? (
            <div className="py-12 text-center text-xs text-zinc-500">
              No messages here yet.
            </div>
          ) : (
            filteredStream.map(renderStreamEvent)
          )}
        </div>

        {/* Composer */}
        <div className="relative p-3.5 pt-2">
          {mentionQuery !== null && mentionCandidates.length > 0 && (
            <div className="absolute bottom-full left-3.5 right-3.5 mb-2 rounded-xl border border-zinc-200/80 dark:border-white/[0.1] bg-surface-1/95 backdrop-blur-xl p-1.5 shadow-2xl z-20 max-h-48 overflow-y-auto">
              {mentionCandidates.map((p, idx) => (
                <button
                  key={p.id}
                  type="button"
                  onClick={() => insertMention(p.handle)}
                  className={cn(
                    "flex w-full items-center justify-between gap-2 rounded-lg px-2.5 py-1.5 text-left text-xs transition-colors",
                    idx === mentionIdx
                      ? "bg-brand-500/15 text-brand-600 dark:text-brand-300"
                      : "text-zinc-700 dark:text-zinc-300 hover:bg-zinc-900/[0.04] dark:hover:bg-white/[0.05]"
                  )}
                >
                  <span className="flex items-center gap-2 min-w-0">
                    <ParticipantAvatar participant={p} size="xs" />
                    <span className="font-medium truncate">{p.name}</span>
                    <span className="font-mono text-[11px] text-zinc-400">
                      @{p.handle}
                    </span>
                  </span>
                  <span className="text-[10px] text-zinc-400 shrink-0">
                    {p.kind === "agent" ? "AI" : p.title || p.role}
                  </span>
                </button>
              ))}
            </div>
          )}

          <form
            onSubmit={handleSendStream}
            className="flex flex-col gap-2 rounded-xl border border-zinc-200/90 dark:border-white/[0.09] bg-white dark:bg-white/[0.035] p-3 shadow-xs focus-within:border-brand-500/60 focus-within:ring-2 focus-within:ring-brand-500/15 transition-all"
          >
            <textarea
              rows={2}
              value={composer}
              onChange={(e) => handleComposerChange(e.target.value)}
              onKeyDown={(e) => {
                if (mentionQuery !== null && mentionCandidates.length > 0) {
                  if (e.key === "ArrowDown") {
                    e.preventDefault();
                    setMentionIdx((i) => (i + 1) % mentionCandidates.length);
                    return;
                  }
                  if (e.key === "ArrowUp") {
                    e.preventDefault();
                    setMentionIdx(
                      (i) =>
                        (i - 1 + mentionCandidates.length) %
                        mentionCandidates.length
                    );
                    return;
                  }
                  if (e.key === "Tab" || (e.key === "Enter" && !e.shiftKey)) {
                    e.preventDefault();
                    insertMention(mentionCandidates[mentionIdx].handle);
                    return;
                  }
                  if (e.key === "Escape") {
                    setMentionQuery(null);
                    return;
                  }
                }
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  handleSendStream();
                }
              }}
              placeholder="Write a message, or type @ to mention someone or ask AI"
              className="w-full resize-none bg-transparent px-1 py-0.5 text-[12.5px] text-zinc-900 dark:text-zinc-100 placeholder:text-zinc-400 focus:outline-hidden"
            />
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-1">
                <button
                  type="button"
                  onClick={() =>
                    handleComposerChange(
                      `${composer}${composer.endsWith(" ") || !composer ? "" : " "}@`
                    )
                  }
                  className="inline-flex items-center gap-1 rounded-full px-2.5 py-1 text-[11px] text-zinc-500 hover:bg-zinc-900/[0.05] dark:hover:bg-white/[0.06] hover:text-zinc-900 dark:hover:text-zinc-200 transition-colors"
                >
                  <AtSign className="h-3 w-3" /> Mention
                </button>
                <button
                  type="button"
                  disabled={uploading}
                  onClick={() => fileInputRef.current?.click()}
                  className="inline-flex items-center gap-1 rounded-full px-2.5 py-1 text-[11px] text-zinc-500 hover:bg-zinc-900/[0.05] dark:hover:bg-white/[0.06] hover:text-zinc-900 dark:hover:text-zinc-200 transition-colors"
                  title="Attach a file to this project"
                >
                  <Paperclip className="h-3 w-3" />
                  {uploading ? "Uploading..." : "Attach"}
                </button>
              </div>
              <Button
                type="submit"
                size="xs"
                variant="primary"
                disabled={!composer.trim() || busyAction === "stream"}
              >
                <Send className="h-3 w-3" />
                {busyAction === "stream" ? "Sending…" : "Send"}
              </Button>
            </div>
          </form>
        </div>
      </div>

      {/* Deliverable Viewer Modal */}
      <Modal
        open={Boolean(activeDeliverableTask)}
        onClose={() => setActiveDeliverableTask(null)}
        title={activeDeliverableTask?.title || "Result"}
        subtitle="Made by AI from this project's document and files. Check it before you rely on it."
        maxWidth="max-w-2xl"
      >
        <div className="max-h-[65vh] overflow-y-auto prose prose-sm dark:prose-invert max-w-none text-xs leading-relaxed">
          <ReactMarkdown remarkPlugins={[remarkGfm]}>
            {activeDeliverableTask?.agent_output || "_Nothing here yet._"}
          </ReactMarkdown>
        </div>
      </Modal>
    </div>
  );
}
