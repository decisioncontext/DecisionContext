"use client";

import { Button } from "@/components/ui/button";

/** What a reviewer wants to add. Optional, so it never stands between them and the decision. */
export function ReviewNote({
  about,
  value,
  onChange,
  canDecline = true,
  onSendBack,
}: {
  /** What is being decided, for screen readers. */
  about: string;
  value: string;
  onChange: (value: string) => void;
  canDecline?: boolean;
  /** Turns the text into a task for whoever made the suggestion. */
  onSendBack?: () => void;
}) {
  return (
    <div className="space-y-1">
      <textarea
        rows={1}
        maxLength={2000}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        aria-label={`Add something: ${about}`}
        placeholder="Add something (optional)"
        className="block max-h-40 min-h-[34px] w-full resize-none rounded-lg border border-zinc-200 bg-surface-1 px-2.5 py-1.5 text-[13px] leading-relaxed text-zinc-900 [field-sizing:content] placeholder:text-zinc-500 focus:border-brand-500/50 focus:outline-hidden dark:border-white/[0.1] dark:text-zinc-100"
      />
      {value.trim() && (
        <p className="text-[12px] text-zinc-500">
          {canDecline
            ? "Approve to add it with your name, or decline to keep it as the reason."
            : "It is added to the task with your name."}
          {onSendBack && (
            <>
              {" "}
              Does it need changing first?{" "}
              <Button size="xs" variant="secondary" className="ml-1" aria-label={`Send back as a task: ${about}`} onClick={onSendBack}>
                Send back as a task
              </Button>
            </>
          )}
        </p>
      )}
    </div>
  );
}
