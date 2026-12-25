"use client";

import { useState } from "react";
import { Check } from "lucide-react";
import { Button } from "@/components/ui/button";
import { DiffViewer } from "@/components/ui/diff-viewer";
import { ReviewNote } from "@/components/ui/review-note";
import { count } from "@/lib/utils";
import type { FocusFeedItem, Participant } from "@/lib/types";

export interface QuickPick {
  eventId: string | null;
  mutationIds: string[];
  notes: Record<string, string>;
}

const REPLACES = /\s*This replaces: “([\s\S]*)”\s*$/;

/** One row for each suggested change, whatever session, message or meeting it came from. */
function rowsOf(items: FocusFeedItem[], people: Map<string, Participant>) {
  return items.flatMap((item) =>
    item.pending_mutations.map((mut) => {
      const task = mut.target_type === "execution_task" ? item.proposed_tasks.find((t) => t.id === mut.target_id) : undefined;
      const replaces = mut.rationale.match(REPLACES)?.[1] ?? null;
      const assignee = people.get(task?.assignee_id ?? "")?.name;
      return {
        id: mut.id,
        eventId: item.stream_event?.id ?? null,
        nodeId: item.work_node_id,
        project: item.work_node_title,
        title: task ? `New task: ${task.title}` : mut.title,
        reason: task ? (assignee ? `For ${assignee}` : "Nobody assigned yet") : mut.rationale.replace(REPLACES, ""),
        diff: task ? null : mut.diff_unified,
        description: task?.description ?? null,
        replaces,
        care: replaces ? "Changes an earlier decision" : task?.risk_level === "high" ? "High risk" : null,
      };
    })
  );
}

/**
 * All waiting suggestions on one page. Routine ones are ticked, so they take one click together;
 * what changes an earlier decision or is high risk has to be ticked by hand.
 */
export function QuickReview({
  items,
  people,
  onApprove,
  onDecline,
  onOpenNode,
}: {
  items: FocusFeedItem[];
  people: Map<string, Participant>;
  onApprove: (picks: QuickPick[]) => Promise<void>;
  onDecline: (mutationId: string, note?: string, sendBack?: boolean) => Promise<void>;
  onOpenNode: (nodeId: string) => void;
}) {
  const [ticks, setTicks] = useState<Record<string, boolean>>({});
  const [notes, setNotes] = useState<Record<string, string>>({});
  const [open, setOpen] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const rows = rowsOf(items, people);
  // What arrives while the page is open must not slip in under the button.
  const [shownFirst] = useState(() => new Set(rows.map((r) => r.id)));
  const ticked = (row: (typeof rows)[number]) => ticks[row.id] ?? (!row.care && shownFirst.has(row.id));
  const chosen = rows.filter(ticked);
  const projects = [...new Set(rows.map((r) => r.nodeId))];

  const run = async (action: () => Promise<void>) => {
    setBusy(true);
    try {
      await action();
    } finally {
      setBusy(false);
    }
  };

  const approve = () =>
    run(() => {
      const picks = new Map<string, QuickPick>();
      for (const row of chosen) {
        const key = row.eventId ?? row.id;
        const pick = picks.get(key) ?? { eventId: row.eventId, mutationIds: [], notes: {} };
        pick.mutationIds.push(row.id);
        if (notes[row.id]?.trim()) pick.notes[row.id] = notes[row.id].trim();
        picks.set(key, pick);
      }
      return onApprove([...picks.values()]);
    });

  return (
    <div className="mx-auto max-w-3xl space-y-6 px-4 py-5 md:px-6 md:py-8 lg:px-10">
      <div className="space-y-1">
        <h2 className="text-xl font-semibold leading-snug tracking-tight text-zinc-950 dark:text-zinc-50">
          Review all at once
        </h2>
        <p className="text-[13.5px] leading-relaxed text-zinc-600 dark:text-zinc-400">
          Untick what you are not sure about. It keeps waiting.
        </p>
      </div>

      {projects.map((nodeId) => {
        const own = rows.filter((r) => r.nodeId === nodeId);
        return (
          <section key={nodeId} aria-label={own[0].project} className="space-y-2">
            <button
              type="button"
              onClick={() => onOpenNode(nodeId)}
              className="text-[13px] font-semibold text-zinc-950 hover:text-brand-600 dark:text-zinc-100 dark:hover:text-brand-400"
            >
              {own[0].project}
            </button>
            <ul className="divide-y divide-zinc-200/70 rounded-xl border border-zinc-200/80 dark:divide-white/[0.06] dark:border-white/[0.08]">
              {own.map((row) => (
                <li key={row.id} className="space-y-2.5 px-3.5 py-3">
                  <div className="flex items-start gap-3">
                    <input
                      type="checkbox"
                      id={`pick-${row.id}`}
                      checked={ticked(row)}
                      onChange={(e) => setTicks((prev) => ({ ...prev, [row.id]: e.target.checked }))}
                      className="mt-0.5 h-4 w-4 shrink-0 accent-brand-600"
                    />
                    <div className="min-w-0 flex-1">
                      <label
                        htmlFor={`pick-${row.id}`}
                        className="block cursor-pointer text-[13.5px] font-medium leading-snug text-zinc-950 dark:text-zinc-100"
                      >
                        {row.title}
                      </label>
                      <p className="mt-0.5 text-[12.5px] leading-relaxed text-zinc-600 dark:text-zinc-400">{row.reason}</p>
                      {!shownFirst.has(row.id) && (
                        <p className="mt-0.5 text-[12.5px] text-brand-700 dark:text-brand-300">Just arrived</p>
                      )}
                      {row.care && (
                        <p className="mt-0.5 text-[12.5px] leading-relaxed text-amber-700 dark:text-amber-300">
                          {row.care}
                          {row.replaces && `: “${row.replaces}”`}
                        </p>
                      )}
                    </div>
                    <Button
                      size="xs"
                      variant="ghost"
                      aria-expanded={open === row.id}
                      aria-label={`${open === row.id ? "Close" : "Details"}: ${row.title}`}
                      onClick={() => setOpen(open === row.id ? null : row.id)}
                    >
                      {open === row.id ? "Close" : "Details"}
                    </Button>
                  </div>
                  {open === row.id && (
                    <div className="space-y-2.5 pl-7">
                      {row.diff !== null ? (
                        <DiffViewer diff={row.diff} maxHeight="max-h-60" />
                      ) : (
                        <p className="whitespace-pre-wrap text-[12.5px] leading-relaxed text-zinc-700 dark:text-zinc-300">
                          {row.description || "This task has no description."}
                        </p>
                      )}
                      <ReviewNote
                        about={row.title}
                        value={notes[row.id] ?? ""}
                        onChange={(text) => setNotes((prev) => ({ ...prev, [row.id]: text }))}
                        onSendBack={() => run(() => onDecline(row.id, notes[row.id].trim(), true))}
                      />
                      <Button
                        size="xs"
                        variant="secondary"
                        disabled={busy}
                        onClick={() => run(() => onDecline(row.id, notes[row.id]?.trim() || undefined))}
                      >
                        Decline
                      </Button>
                    </div>
                  )}
                </li>
              ))}
            </ul>
          </section>
        );
      })}

      <div className="sticky bottom-0 -mx-4 flex items-center gap-3 border-t border-zinc-200/70 bg-surface-1/95 px-4 py-3 backdrop-blur dark:border-white/[0.06] md:mx-0 md:px-0">
        <Button size="sm" variant="primary" disabled={busy || chosen.length === 0} onClick={approve}>
          <Check className="h-3.5 w-3.5" /> Approve {chosen.length}
        </Button>
        {rows.length > chosen.length && (
          <span className="text-[12.5px] text-zinc-500">{count(rows.length - chosen.length, "other")} will keep waiting</span>
        )}
      </div>
    </div>
  );
}
