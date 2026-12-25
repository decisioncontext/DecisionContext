"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";
import {
  AtSign,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  FileDiff,
  Gavel,
  Mail,
  MessageSquare,
  ShieldAlert,
  Sparkles,
  Users,
} from "lucide-react";
import { api } from "@/lib/api";
import { count, formatRelativeTime } from "@/lib/utils";
import type { Explanation } from "@/lib/story";
import type { CatchUpItem, NodeCatchUp, Participant } from "@/lib/types";
import { Button } from "@/components/ui/button";
import { DiffViewer } from "@/components/ui/diff-viewer";
import { ReviewNote } from "@/components/ui/review-note";

const NEEDS_ICON: Record<string, typeof Gavel> = {
  approval: FileDiff,
  task_gate: ShieldAlert,
  mention: AtSign,
  email: Mail,
  assigned: CheckCircle2,
};

/**
 * What needs this person, then what changed since they last looked. The brief is fetched when the
 * project opens (which also marks it seen server-side) and again when something new needs a decision.
 */
export function CatchUpPanel({
  nodeId,
  actorOverride,
  participants,
  busyAction,
  onApproveMutation,
  onRejectMutation,
  onApproveTaskGate,
  onSeen,
  pendingIds,
  explanations,
  canClearGate,
}: {
  nodeId: string;
  actorOverride: string | null;
  participants: Participant[];
  busyAction: string | null;
  onApproveMutation: (mutationId: string, note?: string) => Promise<void>;
  onRejectMutation: (mutationId: string, note?: string, sendBack?: boolean) => Promise<void>;
  onApproveTaskGate: (taskId: string, note?: string) => Promise<void>;
  /** Proposals and gates still open now: a teammate may have handled some since this brief loaded. */
  pendingIds: Set<string>;
  /** Where each open item came from and what approving it does. */
  explanations: Map<string, Explanation>;
  canClearGate: boolean;
  /** Called once the node is marked seen, so badges can clear without a refetch. */
  onSeen?: (nodeId: string) => void;
}) {
  const [brief, setBrief] = useState<NodeCatchUp | null>(null);
  const [showChanges, setShowChanges] = useState(false);
  const [showDiff, setShowDiff] = useState(false);
  const [aiSummary, setAiSummary] = useState<string | null>(null);
  const [summarizing, setSummarizing] = useState(false);
  const [notes, setNotes] = useState<Record<string, string>>({});
  const [reviewing, setReviewing] = useState<Record<string, boolean>>({});
  const [handled, setHandled] = useState<Set<string>>(new Set());
  const nodeRef = useRef(nodeId);
  const onSeenRef = useRef(onSeen);
  onSeenRef.current = onSeen;

  useEffect(() => {
    nodeRef.current = nodeId;
    setBrief(null);
    setShowChanges(false);
    setShowDiff(false);
    setAiSummary(null);
    setReviewing({});
    setHandled(new Set());
    let cancelled = false;
    let loaded = false;
    const markSeen = () =>
      api
        .markNodeSeen(actorOverride, nodeId)
        .then(() => onSeenRef.current?.(nodeId))
        .catch(() => {});
    api
      .getNodeCatchUp(actorOverride, nodeId)
      .then((b) => {
        // A cancelled load (e.g. React dev double-mount) must not mark anything seen.
        if (cancelled) return;
        loaded = true;
        setBrief(b);
        markSeen();
      })
      .catch(() => {});
    return () => {
      cancelled = true;
      // Leaving the node: what arrived while it was open counts as seen too.
      if (loaded) markSeen();
    };
  }, [nodeId, actorOverride]);

  // A new proposal or gate arrived while the project is open: load it into the list.
  const since = brief?.since ?? null;
  const known = new Set(brief?.needs_you.map((i) => i.ref_id));
  const newIds = brief ? [...pendingIds].filter((id) => !known.has(id)).sort().join() : "";
  useEffect(() => {
    if (!newIds) return;
    let cancelled = false;
    api
      .getNodeCatchUp(actorOverride, nodeId, since)
      .then((b) => {
        // Asking from a fixed time makes the server call it a return visit; keep what it was.
        if (!cancelled) setBrief((prev) => ({ ...b, first_visit: prev?.first_visit ?? b.first_visit }));
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
    // `since` is fixed once the first brief is in; `newIds` decides when to look again.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [newIds, nodeId, actorOverride]);

  if (!brief) return null;
  const needs = brief.needs_you.filter(
    (i) =>
      !handled.has(i.ref_id) &&
      ((i.kind !== "approval" && i.kind !== "task_gate") || pendingIds.has(i.ref_id))
  );
  if (brief.total_changes === 0 && needs.length === 0) return null;

  const nameOf = (id: string | null) =>
    participants.find((p) => p.id === id)?.name ?? "";

  const act = async (item: CatchUpItem, run: (id: string, note?: string) => Promise<void>) => {
    try {
      await run(item.ref_id, notes[item.ref_id]?.trim() || undefined);
      setHandled((prev) => new Set(prev).add(item.ref_id));
    } catch {
      // The parent already showed the error (e.g. a 409 spec conflict); keep the item listed.
    }
  };

  const summarize = async () => {
    setSummarizing(true);
    try {
      const res = await api.summarizeNodeCatchUp(actorOverride, nodeId, brief.since);
      if (nodeRef.current === nodeId) setAiSummary(res.summary);
    } catch (err) {
      setAiSummary(err instanceof Error ? err.message : "Summary unavailable");
    } finally {
      setSummarizing(false);
    }
  };

  const section = (
    label: string,
    Icon: typeof Gavel,
    items: CatchUpItem[],
    render: (i: CatchUpItem) => ReactNode
  ) =>
    items.length > 0 && (
      <div className="space-y-1">
        <div className="flex items-center gap-1.5 text-[12px] font-medium text-zinc-500">
          <Icon className="h-3 w-3" /> {label}
        </div>
        <ul className="space-y-1">
          {items.map((i) => (
            <li key={`${i.kind}-${i.ref_id}`} className="text-[13px] leading-snug text-zinc-700 dark:text-zinc-300">
              {render(i)}
            </li>
          ))}
        </ul>
      </div>
    );

  return (
    <section aria-label="Catch-up brief" className="space-y-3">
      {needs.length > 0 && (
        <div id="needs-you" className="overflow-hidden rounded-xl border border-amber-500/30 bg-amber-500/[0.05]">
          <h3 className="px-4 pb-1 pt-3 text-[13px] font-semibold text-zinc-950 dark:text-zinc-100">
            {count(needs.length, "thing")} {needs.length === 1 ? "needs" : "need"} you
          </h3>
          <ul className="divide-y divide-amber-500/15">
            {needs.map((item) => {
              const Icon = NEEDS_ICON[item.kind] ?? Gavel;
              const actionable = item.kind === "approval" || item.kind === "task_gate";
              // A single decision is shown in full; several stay short until opened.
              const reviewOpen = actionable && (reviewing[item.ref_id] ?? needs.length === 1);
              const explained = explanations.get(item.ref_id);
              const title = item.title.replace(/^(Add task:) \[HIGH RISK\] /, "$1 ");
              const blocked = item.kind === "task_gate" && !canClearGate;
              return (
                <li key={`${item.kind}-${item.ref_id}`} className="space-y-2.5 px-4 py-2.5">
                  <div className="flex items-start justify-between gap-3">
                    <div className="flex min-w-0 items-start gap-2.5">
                      <Icon className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-700 dark:text-amber-300" />
                      <div className="min-w-0">
                        <p className="text-[13px] font-medium leading-snug text-zinc-900 dark:text-zinc-100">{title}</p>
                        {!actionable && item.detail && (
                          <p className="mt-0.5 text-[12.5px] text-zinc-600 dark:text-zinc-400">{item.detail}</p>
                        )}
                        {item.kind === "task_gate" && (
                          <p className="mt-0.5 text-[12.5px] text-zinc-600 dark:text-zinc-400">{item.detail}</p>
                        )}
                      </div>
                    </div>
                    {actionable && (
                      <Button
                        size="xs"
                        variant={reviewOpen ? "ghost" : "secondary"}
                        aria-expanded={reviewOpen}
                        aria-label={`${reviewOpen ? "Close" : "Review"}: ${title}`}
                        onClick={() => setReviewing((prev) => ({ ...prev, [item.ref_id]: !reviewOpen }))}
                      >
                        {reviewOpen ? "Close" : "Review"}
                      </Button>
                    )}
                  </div>
                  {/* Approve appears only next to what is being approved. */}
                  {reviewOpen && (
                    <div className="space-y-2.5 pl-6 text-[12.5px] leading-relaxed text-zinc-700 dark:text-zinc-300">
                      {explained?.why && (
                        <p>
                          <span className="font-medium text-zinc-900 dark:text-zinc-100">Why: </span>
                          {explained.why}
                        </p>
                      )}
                      {item.kind === "approval" ? (
                        <DiffViewer diff={item.diff_unified} maxHeight="max-h-56" />
                      ) : (
                        <p className="max-h-56 overflow-y-auto whitespace-pre-wrap">
                          {item.description || "This task has no description."}
                        </p>
                      )}
                      {explained && (
                        <p>
                          <span className="font-medium text-zinc-900 dark:text-zinc-100">If you approve: </span>
                          {explained.then}
                        </p>
                      )}
                      {!blocked && (
                        <ReviewNote
                          about={title}
                          value={notes[item.ref_id] ?? ""}
                          onChange={(text) => setNotes((prev) => ({ ...prev, [item.ref_id]: text }))}
                          canDecline={item.kind === "approval"}
                          onSendBack={
                            item.kind === "approval" ? () => act(item, (id, note) => onRejectMutation(id, note, true)) : undefined
                          }
                        />
                      )}
                      <div className="flex flex-wrap items-center gap-2">
                        <Button
                          size="xs"
                          variant="primary"
                          disabled={busyAction === item.ref_id || blocked}
                          onClick={() => act(item, item.kind === "task_gate" ? onApproveTaskGate : onApproveMutation)}
                        >
                          Approve
                        </Button>
                        {item.kind === "approval" && (
                          <Button
                            size="xs"
                            variant="ghost"
                            disabled={busyAction === item.ref_id}
                            onClick={() => act(item, onRejectMutation)}
                          >
                            Decline
                          </Button>
                        )}
                        {blocked && <span className="text-zinc-500">Someone with approval rights has to do this.</span>}
                      </div>
                    </div>
                  )}
                </li>
              );
            })}
          </ul>
        </div>
      )}

      {brief.total_changes > 0 && (
        <div className="rounded-xl border border-zinc-200/80 dark:border-white/[0.08]">
          <button
            type="button"
            aria-expanded={showChanges}
            onClick={() => setShowChanges((v) => !v)}
            className="flex w-full items-center gap-2 px-4 py-2.5 text-left text-[13px]"
          >
            {showChanges ? (
              <ChevronDown className="h-3.5 w-3.5 shrink-0 text-zinc-400" />
            ) : (
              <ChevronRight className="h-3.5 w-3.5 shrink-0 text-zinc-400" />
            )}
            <span className="min-w-0 text-zinc-900 dark:text-zinc-100">
              <span className="text-zinc-500">
                {brief.first_visit ? "So far: " : `Since you were here ${formatRelativeTime(brief.since)}: `}
              </span>
              {brief.changes.charAt(0).toLowerCase() + brief.changes.slice(1)}
            </span>
          </button>

          {showChanges && (
            <div className="space-y-4 border-t border-zinc-200/70 dark:border-white/[0.06] px-4 py-3.5">
              {aiSummary ? (
                <p className="whitespace-pre-wrap text-[13px] leading-relaxed text-zinc-800 dark:text-zinc-200">{aiSummary}</p>
              ) : (
                <Button size="xs" variant="secondary" onClick={summarize} disabled={summarizing}>
                  <Sparkles className="h-3 w-3" /> {summarizing ? "Summarizing…" : "Sum this up for me"}
                </Button>
              )}
              <div className="grid gap-4 sm:grid-cols-2">
                {section("Decided", Gavel, brief.decisions, (i) => (
                  <>
                    {i.title}
                    {i.actor_id && <span className="text-zinc-500"> · {nameOf(i.actor_id)}</span>}
                  </>
                ))}
                {section("Meetings", Users, brief.meetings, (i) => (
                  <span title={i.detail}>{i.title}</span>
                ))}
                {section("Finished", CheckCircle2, brief.tasks_done, (i) => (
                  <>
                    {i.title}
                    {i.detail && <span className="text-zinc-500"> · {i.detail}</span>}
                  </>
                ))}
                {section("New tasks", CheckCircle2, brief.tasks_new, (i) => (
                  <>
                    {i.title}
                    {i.detail && <span className="text-zinc-500"> · {i.detail}</span>}
                  </>
                ))}
                {section("Email", Mail, brief.emails, (i) => (
                  <>
                    {i.title} <span className="text-zinc-500">· {i.detail}</span>
                  </>
                ))}
                {brief.discussion_count > 0 &&
                  section(
                    `${count(brief.discussion_count, "message")} from ${brief.discussion_people.join(", ")}`,
                    MessageSquare,
                    brief.discussion_highlights,
                    (i) => (
                      <span className="line-clamp-2">
                        <span className="font-medium">{i.title}:</span> {i.detail}
                      </span>
                    )
                  )}
              </div>
              {brief.spec_change && (
                <div className="space-y-2">
                  <button
                    type="button"
                    aria-expanded={showDiff}
                    onClick={() => setShowDiff((v) => !v)}
                    className="text-[12.5px] font-medium text-brand-600 dark:text-brand-400 hover:underline"
                  >
                    {showDiff ? "Hide what changed in the document" : "See what changed in the document"}
                  </button>
                  {showDiff && (
                    <>
                      <DiffViewer diff={brief.spec_change.diff_unified} />
                      {brief.spec_change.diff_truncated && (
                        <p className="text-[12px] text-zinc-500">This is only the first part. The change history has the rest.</p>
                      )}
                    </>
                  )}
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </section>
  );
}
