"use client";

import { useState } from "react";
import { CheckSquare, FileText, Mail, MessageSquare, PencilLine, Terminal, Users } from "lucide-react";
import { cn, count, formatRelativeTime } from "@/lib/utils";
import type { StepTone, Story } from "@/lib/story";

const KIND_ICON = {
  message: MessageSquare,
  email: Mail,
  meeting: Users,
  session: Terminal,
  edit: PencilLine,
} as const;

const TONE_CLASS: Record<StepTone, string> = {
  waiting: "text-amber-700 dark:text-amber-300",
  done: "text-emerald-700 dark:text-emerald-300",
  moving: "text-zinc-500 dark:text-zinc-400",
  stopped: "text-rose-700 dark:text-rose-300",
};

const PAGE = 4;

/** "Why things are the way they are": each cause with what came of it underneath. */
export function ProjectStory({
  stories,
  onOpenEvent,
  onOpenStep,
}: {
  stories: Story[];
  onOpenEvent: (eventId: string) => void;
  onOpenStep: (kind: "document" | "task", waiting: boolean) => void;
}) {
  const [limit, setLimit] = useState(PAGE);

  if (stories.length === 0) {
    return (
      <p className="rounded-lg border border-dashed border-zinc-300/70 dark:border-white/[0.1] px-4 py-5 text-[13px] text-zinc-500">
        Nothing decided yet. When a message, email or meeting leads to a decision or a task, it
        shows up here with the reason behind it.
      </p>
    );
  }

  return (
    <div>
      <ol className="space-y-5">
        {stories.slice(0, limit).map((story) => {
          const Icon = KIND_ICON[story.kind];
          return (
            <li key={story.id} className="relative pl-8">
              {/* The line runs from the cause down through what came of it. */}
              <span aria-hidden className="absolute bottom-1 left-[11px] top-7 w-px bg-zinc-200 dark:bg-white/[0.12]" />
              <span aria-hidden className="absolute left-0 top-0 flex h-6 w-6 items-center justify-center rounded-full bg-zinc-100 dark:bg-white/[0.07] text-zinc-600 dark:text-zinc-300">
                <Icon className="h-3 w-3" />
              </span>
              <div className="flex items-baseline justify-between gap-3 pt-0.5">
                <span className="min-w-0 truncate text-[13px] font-medium text-zinc-950 dark:text-zinc-100">{story.lead}</span>
                <span className="shrink-0 text-[11.5px] text-zinc-500">{formatRelativeTime(story.at)}</span>
              </div>
              {story.quote &&
                (story.eventId ? (
                  <button
                    type="button"
                    onClick={() => onOpenEvent(story.eventId!)}
                    title="Show in the conversation"
                    className="mt-0.5 block text-left text-[13px] leading-relaxed text-zinc-600 dark:text-zinc-300 hover:text-brand-600 dark:hover:text-brand-400"
                  >
                    “{story.quote}”
                  </button>
                ) : (
                  <p className="mt-0.5 text-[13px] leading-relaxed text-zinc-600 dark:text-zinc-300">“{story.quote}”</p>
                ))}
              <ul className="mt-2 space-y-1.5">
                {story.steps.map((step) => {
                  const StepIcon = step.kind === "document" ? FileText : CheckSquare;
                  return (
                    <li key={step.id}>
                      <button
                        type="button"
                        onClick={() => onOpenStep(step.kind, step.tone === "waiting")}
                        className="group flex w-full items-start gap-2 rounded-md text-left"
                      >
                        <StepIcon aria-label={step.kind === "document" ? "Document" : "Task"} className="mt-[3px] h-3.5 w-3.5 shrink-0 text-zinc-400" />
                        <span className="min-w-0 text-[13px] leading-snug text-zinc-800 dark:text-zinc-200 group-hover:text-brand-600 dark:group-hover:text-brand-400">
                          {step.title}
                          <span className={cn("block text-[12px]", TONE_CLASS[step.tone])}>{step.status}</span>
                          {step.note && (
                            <span className="block text-[12px] text-zinc-600 dark:text-zinc-400">“{step.note}”</span>
                          )}
                        </span>
                      </button>
                    </li>
                  );
                })}
              </ul>
            </li>
          );
        })}
      </ol>
      {stories.length > limit && (
        <button
          type="button"
          onClick={() => setLimit((n) => n + 10)}
          className="mt-4 text-[12.5px] font-medium text-brand-600 dark:text-brand-400 hover:underline"
        >
          Show {count(Math.min(10, stories.length - limit), "earlier one")}
        </button>
      )}
    </div>
  );
}
