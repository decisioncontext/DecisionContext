"use client";

import { useEffect, useState, type ReactNode } from "react";
import {
  ArrowUpRight,
  Check,
  CheckCircle2,
  CheckSquare,
  ChevronLeft,
  FileText,
  ListChecks,
  MessageSquarePlus,
  Reply,
  Send,
  Video,
} from "lucide-react";
import { canClearGates, cn, count, formatRelativeTime, plainText } from "@/lib/utils";
import { afterApproval, afterGateApproval } from "@/lib/story";
import type { FocusFeedItem, Participant } from "@/lib/types";
import { Button } from "@/components/ui/button";
import { ParticipantAvatar } from "@/components/ui/avatar";
import { DiffViewer } from "@/components/ui/diff-viewer";
import { ReviewNote } from "@/components/ui/review-note";
import { QuickReview, type QuickPick } from "@/components/QuickReview";

const KIND_WORDS: Record<FocusFeedItem["item_kind"], string> = {
  approval_proposal: "Suggested change",
  approval_task: "Task to approve",
  external_bridge: "Email to answer",
  blocker: "Blocked",
  mention: "You were mentioned",
};

const SECTION_HEADING = "text-[12.5px] font-semibold text-zinc-950 dark:text-zinc-100";

type FilterKind = "all" | "approval" | "external_bridge" | "blocker" | "mention";

/** The list entry for every suggestion together. */
const ALL = "all-suggestions";

export function FocusFeedView({
  items,
  actor,
  participants,
  busyId,
  onApproveMutation,
  onRejectMutation,
  onApproveAllEvent,
  onApproveMany,
  onApproveTaskGate,
  onSteerEvent,
  onEscalateEvent,
  onResolveEvent,
  onSendOutboundReply,
  onOpenNode,
  emptyAction,
}: {
  items: FocusFeedItem[];
  actor: Participant;
  participants: Participant[];
  busyId: string | null;
  onApproveMutation: (mutationId: string, note?: string) => Promise<void>;
  onRejectMutation: (mutationId: string, note?: string, sendBack?: boolean) => Promise<void>;
  onApproveAllEvent: (eventId: string, mutationIds: string[], notes: Record<string, string>) => Promise<void>;
  onApproveMany: (picks: QuickPick[]) => Promise<void>;
  onApproveTaskGate: (taskId: string, note?: string) => Promise<void>;
  onSteerEvent: (eventId: string, instruction: string) => Promise<void>;
  onEscalateEvent: (eventId: string) => Promise<void>;
  onResolveEvent: (eventId: string) => Promise<void>;
  onSendOutboundReply: (
    workNodeId: string,
    payload: {
      external_to: string;
      subject: string;
      body: string;
      in_reply_to_event_id: string;
    }
  ) => Promise<void>;
  onOpenNode: (nodeId: string) => void;
  /** Shown under the empty state, e.g. first steps in a new workspace. */
  emptyAction?: ReactNode;
}) {
  const [filter, setFilter] = useState<FilterKind>("all");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  // Phones show either the queue or one item; from `md` up both are visible.
  const [detailOpen, setDetailOpen] = useState(false);
  const [steeringId, setSteeringId] = useState<string | null>(null);
  const [steerInput, setSteerInput] = useState("");
  // What the reviewer wants to add, by the change or task it is about.
  const [notes, setNotes] = useState<Record<string, string>>({});
  const noteFor = (id: string) => notes[id]?.trim() || undefined;
  const [replyOpen, setReplyOpen] = useState(false);
  const [replyBody, setReplyBody] = useState("");

  const partMap = new Map(participants.map((p) => [p.id, p]));

  const kindOf = (item: FocusFeedItem): FilterKind =>
    item.item_kind === "approval_proposal" || item.item_kind === "approval_task"
      ? "approval"
      : item.item_kind;
  // Only offer the kinds that are actually waiting.
  const kinds = (
    [
      ["approval", "To approve"],
      ["external_bridge", "Emails"],
      ["blocker", "Blocked"],
      ["mention", "Mentions"],
    ] as [FilterKind, string][]
  ).filter(([kind]) => items.some((i) => kindOf(i) === kind));
  const activeFilter = kinds.some(([kind]) => kind === filter) ? filter : "all";

  const filtered = items.filter((item) => {
    return activeFilter === "all" || kindOf(item) === activeFilter;
  });

  // Several suggestions are quicker to decide on one page than one after the other.
  const suggested = filtered.filter((i) => i.item_kind === "approval_proposal" && i.pending_mutations.length > 0);
  const together = suggested.length > 1;
  const reviewAll = together && (selectedId === null || selectedId === ALL);

  useEffect(() => {
    if (together && (selectedId === null || selectedId === ALL)) return;
    if (filtered.length === 0) {
      setSelectedId(null);
      return;
    }
    if (!selectedId || !filtered.some((i) => i.id === selectedId)) {
      setSelectedId(filtered[0].id);
    }
  }, [filtered, selectedId, together]);

  const selected = filtered.find((i) => i.id === selectedId) || filtered[0] || null;

  const handleSteerSubmit = async (eventId: string) => {
    if (!steerInput.trim()) return;
    await onSteerEvent(eventId, steerInput.trim());
    setSteerInput("");
    setSteeringId(null);
  };

  if (items.length === 0) {
    return (
      <div className="flex h-full flex-col items-center justify-center p-8 text-center">
        <div className="flex h-12 w-12 items-center justify-center rounded-xl bg-emerald-500/12 text-emerald-500 mb-3 ring-1 ring-emerald-500/20">
          <CheckCircle2 className="h-6 w-6" />
        </div>
        <h2 className="text-sm font-semibold text-zinc-950 dark:text-zinc-100">
          All caught up
        </h2>
        <p className="mt-1 max-w-md text-xs text-zinc-500">
          Nothing is waiting for you, {actor.name.split(" ")[0]}. Decisions, mentions and emails that need you show up here.
        </p>
        {emptyAction}
      </div>
    );
  }

  const eventId = selected?.stream_event?.id;
  const senderEmail = String(
    selected?.stream_event?.metadata_json?.external_from || ""
  );
  const emailSubject = String(
    selected?.stream_event?.metadata_json?.subject || "Update"
  );
  const isBusy =
    selected &&
    (busyId === selected.id ||
      (eventId && busyId === eventId) ||
      (selected.approval_task && busyId === selected.approval_task.id));
  const severalChanges = (selected?.pending_mutations.length ?? 0) > 1;
  const outcomes = selected
    ? selected.approval_task
      ? [afterGateApproval(partMap.get(selected.approval_task.assignee_id ?? ""))]
      : selected.pending_mutations.map((m) => {
          const task = selected.proposed_tasks.find((t) => t.id === m.target_id);
          return afterApproval(
            m.target_type === "execution_task" ? "task" : "document",
            task,
            partMap.get(task?.assignee_id ?? "")
          );
        })
    : [];

  return (
    <div className="flex h-full overflow-hidden">
      {/* Left Triage Queue */}
      <div className={cn("w-full shrink-0 flex-col md:flex md:w-[300px] lg:w-[360px] border-r border-zinc-200/70 dark:border-white/[0.06] bg-zinc-50/50 dark:bg-white/[0.015]", detailOpen ? "hidden" : "flex")}>
        <div className="border-b border-zinc-200/70 dark:border-white/[0.06] px-4 py-3.5 space-y-3">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold tracking-tight text-zinc-950 dark:text-zinc-100">
              Needs you
            </span>
            <span className="text-[12px] tabular-nums text-zinc-500">{items.length}</span>
          </div>

          {kinds.length > 1 && (
          <div className="flex flex-wrap gap-1">
            {([["all", "All"], ...kinds] as [FilterKind, string][]).map(([key, label]) => (
              <button
                key={key}
                onClick={() => setFilter(key)}
                className={cn(
                  "rounded-full px-2.5 py-1 text-[11px] font-medium transition-all",
                  activeFilter === key
                    ? "bg-zinc-900/[0.07] dark:bg-white/[0.09] text-zinc-950 dark:text-white"
                    : "text-zinc-500 hover:text-zinc-900 dark:hover:text-zinc-200"
                )}
              >
                {label}
              </button>
            ))}
          </div>
          )}
        </div>

        <div className="flex-1 overflow-y-auto p-2 space-y-1">
          {filtered.length === 0 ? (
            <div className="p-6 text-center text-xs text-zinc-500">
              No items match this filter.
            </div>
          ) : (
            <>
            {together && (
              <button
                type="button"
                onClick={() => {
                  setSelectedId(ALL);
                  setDetailOpen(true);
                }}
                className={cn(
                  "flex w-full items-center gap-3 rounded-lg px-3 py-2.5 text-left transition-all duration-150",
                  reviewAll
                    ? "bg-white dark:bg-white/[0.07] shadow-xs ring-1 ring-zinc-200/90 dark:ring-white/[0.09]"
                    : "hover:bg-zinc-900/[0.035] dark:hover:bg-white/[0.035]"
                )}
              >
                <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-md bg-brand-500/12 text-brand-600 dark:text-brand-400">
                  <ListChecks className="h-3.5 w-3.5" />
                </span>
                <span className="min-w-0">
                  <span className="block text-[12.5px] font-medium text-zinc-950 dark:text-zinc-100">Review all at once</span>
                  <span className="block text-[11.5px] text-zinc-500 dark:text-zinc-400">
                    {count(suggested.reduce((n, i) => n + i.pending_mutations.length, 0), "suggestion")}
                  </span>
                </span>
              </button>
            )}
            {filtered.map((item) => {
              const active = !reviewAll && selected?.id === item.id;
              return (
                <button
                  key={item.id}
                  onClick={() => {
                    setSelectedId(item.id);
                    setDetailOpen(true);
                    setReplyOpen(false);
                    setSteeringId(null);
                  }}
                  className={cn(
                    "flex w-full items-start gap-3 rounded-lg px-3 py-2.5 text-left transition-all duration-150",
                    active
                      ? "bg-white dark:bg-white/[0.07] shadow-xs ring-1 ring-zinc-200/90 dark:ring-white/[0.09]"
                      : "hover:bg-zinc-900/[0.035] dark:hover:bg-white/[0.035]"
                  )}
                >
                  <ParticipantAvatar participant={item.author} size="sm" />
                  <div className="min-w-0 flex-1 space-y-1.5">
                    <div className="flex items-center justify-between gap-2">
                      <span className="truncate text-[11px] font-medium text-zinc-500 dark:text-zinc-400">
                        {item.work_node_title}
                      </span>
                      <span className="shrink-0 text-[10px] text-zinc-400">
                        {formatRelativeTime(item.created_at)}
                      </span>
                    </div>
                    <div className="text-[12.5px] font-medium text-zinc-950 dark:text-zinc-100 line-clamp-2 leading-snug">
                      {item.title}
                    </div>
                    <div className={cn("text-[11.5px]", item.item_kind === "blocker" ? "text-rose-700 dark:text-rose-300" : "text-zinc-500 dark:text-zinc-400")}>
                      {KIND_WORDS[item.item_kind]}
                      {item.item_kind === "approval_task" && item.approval_task?.risk_level === "high" && ", high risk"}
                    </div>
                  </div>
                </button>
              );
            })}
            </>
          )}
        </div>
      </div>

      {/* Right Focused Decision Detail */}
      <div className={cn("min-w-0 flex-1 overflow-y-auto md:block", !detailOpen && "hidden")}>
        <button
          type="button"
          onClick={() => setDetailOpen(false)}
          className="flex items-center gap-1 px-4 pt-3 text-xs font-medium text-zinc-600 dark:text-zinc-300 md:hidden"
        >
          <ChevronLeft className="h-4 w-4" /> Needs you
        </button>
        {reviewAll ? (
          <QuickReview
            items={suggested}
            people={partMap}
            onApprove={onApproveMany}
            onDecline={onRejectMutation}
            onOpenNode={onOpenNode}
          />
        ) : selected ? (
          <div className="mx-auto max-w-3xl px-4 py-5 md:px-6 lg:px-10 md:py-8 space-y-6">
            <div className="space-y-2">
              <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[12.5px] text-zinc-500 dark:text-zinc-400">
                <span>{KIND_WORDS[selected.item_kind]}</span>
                <span aria-hidden>·</span>
                <button
                  onClick={() => onOpenNode(selected.work_node_id)}
                  className="inline-flex items-center gap-1 font-medium text-zinc-700 dark:text-zinc-300 hover:text-brand-600 dark:hover:text-brand-400"
                >
                  {selected.work_node_title}
                  <ArrowUpRight className="h-3 w-3" />
                </button>
                <span aria-hidden>·</span>
                <span>{formatRelativeTime(selected.created_at)}</span>
              </div>
              <h2 className="text-xl font-semibold tracking-tight text-zinc-950 dark:text-zinc-50 leading-snug">
                {selected.title}
              </h2>
            </div>

            {selected.origin && (
              <section className="space-y-1">
                <h3 className={SECTION_HEADING}>Why</h3>
                <p className="text-[13.5px] leading-relaxed text-zinc-700 dark:text-zinc-300">
                  {selected.origin.kind === "meeting"
                    ? "In a meeting"
                    : selected.origin.kind === "session"
                    ? `${selected.origin.who} decided this while coding with AI`
                    : `${selected.origin.who} ${selected.origin.kind === "email" ? "wrote" : "said"}`}{" "}
                  {formatRelativeTime(selected.origin.at)}: “{plainText(selected.origin.text, 320)}”
                </p>
              </section>
            )}

            {(selected.item_kind === "mention" || selected.item_kind === "blocker") && selected.stream_event && (
              <div className="flex items-start gap-3">
                <ParticipantAvatar participant={selected.author} size="sm" />
                <p className="min-w-0 whitespace-pre-wrap text-[13.5px] leading-relaxed text-zinc-800 dark:text-zinc-200">
                  {selected.stream_event.content}
                </p>
              </div>
            )}

            {/* External Email Content + Direct Reply */}
            {selected.item_kind === "external_bridge" &&
              selected.stream_event && (
                <div className="rounded-xl border border-zinc-200/80 dark:border-white/[0.08] bg-zinc-50/70 dark:bg-white/[0.025] p-5 space-y-3.5">
                  <div className="text-[13px] leading-relaxed text-zinc-800 dark:text-zinc-200 whitespace-pre-wrap">
                    {/* The first line repeats the sender and subject in Markdown. */}
                    {selected.stream_event.content.replace(/^\*\*Inbound[^\n]*\n+/, "")}
                  </div>
                  {senderEmail && (
                    <div className="pt-3 border-t border-zinc-200/70 dark:border-white/[0.06]">
                      {replyOpen ? (
                        <div className="space-y-2.5">
                          <div className="text-xs text-zinc-500">
                            Reply to{" "}
                            <span className="font-mono text-zinc-800 dark:text-zinc-200">
                              {senderEmail}
                            </span>
                          </div>
                          <textarea
                            rows={3}
                            value={replyBody}
                            onChange={(e) => setReplyBody(e.target.value)}
                            placeholder="Write your reply..."
                            className="w-full rounded-lg border border-zinc-200/90 dark:border-white/[0.09] bg-surface-1 p-3 text-xs text-zinc-900 dark:text-zinc-100 focus:border-brand-500/60 focus:outline-hidden"
                          />
                          <div className="flex justify-end gap-2">
                            <Button
                              size="xs"
                              variant="ghost"
                              onClick={() => setReplyOpen(false)}
                            >
                              Cancel
                            </Button>
                            <Button
                              size="xs"
                              variant="primary"
                              onClick={async () => {
                                if (!replyBody.trim() || !eventId) return;
                                await onSendOutboundReply(
                                  selected.work_node_id,
                                  {
                                    external_to: senderEmail,
                                    subject: `Re: ${emailSubject}`,
                                    body: replyBody.trim(),
                                    in_reply_to_event_id: eventId,
                                  }
                                );
                                setReplyBody("");
                                setReplyOpen(false);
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
                          onClick={() => setReplyOpen(true)}
                        >
                          <Reply className="h-3 w-3" /> Reply to {senderEmail}
                        </Button>
                      )}
                    </div>
                  )}
                </div>
              )}

            {/* What changes, next to the reason and the result */}
            {selected.pending_mutations.length > 0 && (
              <section className="space-y-3">
                <h3 className={SECTION_HEADING}>What would change</h3>
                {selected.pending_mutations.map((mut) => {
                  const isTask = mut.target_type === "execution_task";
                  const task = isTask
                    ? selected.proposed_tasks.find((t) => t.id === mut.target_id)
                    : undefined;
                  const assignee = partMap.get(task?.assignee_id ?? "");
                  return (
                    <div
                      key={mut.id}
                      className="rounded-xl border border-zinc-200/80 dark:border-white/[0.08] p-4 space-y-3"
                    >
                      <div className="flex flex-wrap items-start justify-between gap-2">
                        <div className="flex w-full min-w-0 items-start gap-2.5 sm:w-auto sm:flex-1">
                          {isTask ? (
                            <CheckSquare className="mt-0.5 h-4 w-4 shrink-0 text-zinc-400" />
                          ) : (
                            <FileText className="mt-0.5 h-4 w-4 shrink-0 text-zinc-400" />
                          )}
                          <div className="min-w-0">
                            <p className="text-[13.5px] font-medium leading-snug text-zinc-950 dark:text-zinc-100">
                              {task ? `New task: ${task.title}` : mut.title}
                            </p>
                            <p className="mt-0.5 text-[12.5px] leading-relaxed text-zinc-600 dark:text-zinc-400">
                              {task
                                ? [
                                    assignee ? `For ${assignee.name}` : "Nobody assigned yet",
                                    task.risk_level === "high" ? "high risk" : null,
                                  ]
                                    .filter(Boolean)
                                    .join(", ")
                                : mut.rationale}
                            </p>
                          </div>
                        </div>
                        {(severalChanges || !eventId) && (
                          <div className="flex w-full items-center gap-1.5 pl-[26px] sm:w-auto sm:shrink-0 sm:pl-0">
                            <Button
                              size="xs"
                              variant={severalChanges ? "secondary" : "primary"}
                              disabled={busyId === mut.id}
                              onClick={() => onApproveMutation(mut.id, noteFor(mut.id))}
                            >
                              {severalChanges ? "Approve only this" : "Approve"}
                            </Button>
                            <Button
                              size="xs"
                              variant="ghost"
                              disabled={busyId === mut.id}
                              onClick={() => onRejectMutation(mut.id, noteFor(mut.id))}
                            >
                              Decline
                            </Button>
                          </div>
                        )}
                      </div>
                      {task ? (
                        task.description && (
                          <p className="pl-[26px] text-[12.5px] leading-relaxed text-zinc-600 dark:text-zinc-400">
                            {task.description}
                          </p>
                        )
                      ) : (
                        <DiffViewer diff={mut.diff_unified} maxHeight="max-h-60" />
                      )}
                      <ReviewNote
                        about={task ? task.title : mut.title}
                        value={notes[mut.id] ?? ""}
                        onChange={(text) => setNotes((prev) => ({ ...prev, [mut.id]: text }))}
                        onSendBack={() => onRejectMutation(mut.id, noteFor(mut.id), true)}
                      />
                    </div>
                  );
                })}
              </section>
            )}

            {selected.approval_task && (
              <section className="space-y-1">
                <h3 className={SECTION_HEADING}>What it involves</h3>
                <p className="whitespace-pre-wrap text-[13.5px] leading-relaxed text-zinc-700 dark:text-zinc-300">
                  {selected.approval_task.description || "This task has no description. Ask in the project before you approve it."}
                </p>
                {canClearGates(actor) && (
                  <div className="pt-2">
                    <ReviewNote
                      about={selected.approval_task.title}
                      value={notes[selected.approval_task.id] ?? ""}
                      onChange={(text) => setNotes((prev) => ({ ...prev, [selected.approval_task!.id]: text }))}
                      canDecline={false}
                    />
                  </div>
                )}
              </section>
            )}

            {outcomes.length > 0 && (
              <section className="space-y-1">
                <h3 className={SECTION_HEADING}>If you approve</h3>
                <ul className="space-y-1 text-[13.5px] leading-relaxed text-zinc-700 dark:text-zinc-300">
                  {outcomes.map((text, i) => (
                    <li key={i}>{text}</li>
                  ))}
                </ul>
              </section>
            )}

            {/* Inline Steer Form */}
            {eventId && steeringId === eventId && (
              <div className="flex items-center gap-2 rounded-xl border border-brand-500/35 bg-brand-500/[0.05] p-3">
                <input
                  autoFocus
                  type="text"
                  value={steerInput}
                  onChange={(e) => setSteerInput(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") handleSteerSubmit(eventId);
                  }}
                  placeholder="What should be different? AI will suggest it again"
                  className="flex-1 bg-transparent px-2 text-xs text-zinc-900 dark:text-zinc-100 placeholder:text-zinc-400 focus:outline-hidden"
                />
                <Button
                  size="sm"
                  variant="primary"
                  onClick={() => handleSteerSubmit(eventId)}
                >
                  <Send className="h-3.5 w-3.5" /> Send
                </Button>
              </div>
            )}

            {/* Stays in view, so a long change never hides the decision. */}
            <div className="sticky bottom-0 -mx-4 flex flex-wrap items-center gap-2 border-t border-zinc-200/70 dark:border-white/[0.06] bg-surface-1/95 px-4 py-3 backdrop-blur md:mx-0 md:px-0">
              {selected.approval_task && (
                <>
                  <Button
                    size="sm"
                    variant="primary"
                    disabled={Boolean(isBusy) || !canClearGates(actor)}
                    onClick={() => onApproveTaskGate(selected.approval_task!.id, noteFor(selected.approval_task!.id))}
                  >
                    <Check className="h-3.5 w-3.5" /> Approve
                  </Button>
                  <Button size="sm" variant="secondary" onClick={() => onOpenNode(selected.work_node_id)}>
                    Open the project
                  </Button>
                  {!canClearGates(actor) && (
                    <span className="text-[12.5px] text-zinc-500">Someone with approval rights has to do this.</span>
                  )}
                </>
              )}
              {eventId && selected.pending_mutations.length > 0 && (
                <Button
                  size="sm"
                  variant="primary"
                  disabled={Boolean(isBusy)}
                  onClick={() => {
                    const ids = selected.pending_mutations.map((m) => m.id);
                    onApproveAllEvent(eventId, ids, Object.fromEntries(ids.map((id) => [id, notes[id]?.trim() ?? ""])));
                  }}
                >
                  <Check className="h-3.5 w-3.5" />
                  {severalChanges ? `Approve all ${selected.pending_mutations.length}` : "Approve"}
                </Button>
              )}
              {eventId && selected.pending_mutations.length === 1 && (
                <Button
                  size="sm"
                  variant="secondary"
                  disabled={Boolean(isBusy)}
                  onClick={() => onRejectMutation(selected.pending_mutations[0].id, noteFor(selected.pending_mutations[0].id))}
                >
                  Decline
                </Button>
              )}
              {eventId && (
                <>
                  {(selected.item_kind === "mention" ||
                    selected.item_kind === "blocker" ||
                    selected.item_kind === "external_bridge") && (
                    <Button
                      size="sm"
                      variant="secondary"
                      disabled={Boolean(isBusy)}
                      onClick={() => onResolveEvent(eventId)}
                    >
                      <Check className="h-3.5 w-3.5" /> Mark as done
                    </Button>
                  )}
                  <Button
                    size="sm"
                    variant="ghost"
                    disabled={Boolean(isBusy)}
                    aria-expanded={steeringId === eventId}
                    onClick={() => setSteeringId(steeringId === eventId ? null : eventId)}
                  >
                    <MessageSquarePlus className="h-3.5 w-3.5" />
                    {selected.pending_mutations.length > 0 ? "Ask for changes" : "Tell AI what to do"}
                  </Button>
                  <Button size="sm" variant="ghost" disabled={Boolean(isBusy)} onClick={() => onEscalateEvent(eventId)}>
                    <Video className="h-3.5 w-3.5" /> Talk it through
                  </Button>
                </>
              )}
            </div>
          </div>
        ) : (
          <div className="flex h-full items-center justify-center text-xs text-zinc-500">
            Choose something on the left.
          </div>
        )}
      </div>
    </div>
  );
}
