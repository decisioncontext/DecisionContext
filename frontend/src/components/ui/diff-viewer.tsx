"use client";

import type { ReactNode } from "react";
import { cn } from "@/lib/utils";

/** Task and project entries saved by earlier versions carry internal names. */
function plain(text: string): string {
  return text
    .replace(/^\s*\[(HIGH RISK )?ExecutionTask(?::(\w+))?\]\s*/, (_, high, risk) =>
      high || risk === "HIGH" ? "Task: [HIGH RISK] " : "Task: "
    )
    .replace(/^\s*Created WorkNode (.*) \(\w+\)$/, "Project: $1");
}

/** Headings, bullets and bold read as such; the marks themselves only get in the way here. */
function readable(text: string): ReactNode {
  const heading = text.match(/^#{1,6}\s+(.*)$/);
  if (heading) return <strong className="font-semibold">{heading[1]}</strong>;
  return text
    .replace(/^(\s*)[-*]\s+/, "$1• ")
    .split(/(\*\*[^*]+\*\*)/)
    .map((part, i) =>
      /^\*\*[^*]+\*\*$/.test(part) ? <strong key={i} className="font-semibold">{part.slice(2, -2)}</strong> : part
    );
}

/** Shows a unified diff as marked-up text: what is added, what is removed, and a little around it. */
export function DiffViewer({
  diff,
  className,
  maxHeight = "max-h-64",
}: {
  diff: string;
  className?: string;
  maxHeight?: string;
}) {
  // File headers and line numbers are for tools, not for people deciding on a change.
  const lines = (diff || "")
    .split("\n")
    .filter((l, i) => i > 1 || (!l.startsWith("---") && !l.startsWith("+++")))
    .filter((l, i, all) => !(l.startsWith("@@") && i === 0) && !(l === "" && i === all.length - 1));

  if (!lines.some((l) => l.trim())) {
    return (
      <div className="rounded-lg border border-zinc-200/80 dark:border-white/[0.07] bg-surface-0 px-3 py-2 text-xs text-zinc-500">
        No changes to the text.
      </div>
    );
  }

  return (
    <div
      tabIndex={0}
      role="region"
      aria-label="What changes"
      className={cn(
        "overflow-auto rounded-lg border border-zinc-200/80 dark:border-white/[0.08] bg-surface-1 py-1.5 text-[12.5px] leading-relaxed text-zinc-600 dark:text-zinc-400",
        maxHeight,
        className
      )}
    >
      {lines.map((line, idx) => {
        if (line.startsWith("@@")) {
          return (
            <div key={idx} aria-hidden className="px-3 text-zinc-400">
              ⋯
            </div>
          );
        }
        const isAdd = line.startsWith("+");
        const isDel = line.startsWith("-");
        const text = isAdd || isDel || line.startsWith(" ") ? line.slice(1) : line;
        return (
          <div
            key={idx}
            className={cn(
              "flex gap-2 px-3 py-px",
              isAdd && "bg-emerald-500/[0.12] text-emerald-900 dark:text-emerald-200",
              isDel && "bg-rose-500/[0.1] text-rose-900 dark:text-rose-200"
            )}
          >
            <span aria-hidden className="w-2 shrink-0 select-none text-center">
              {isAdd ? "+" : isDel ? "−" : ""}
            </span>
            <span className={cn("min-w-0 whitespace-pre-wrap break-words", isDel && "line-through decoration-rose-500/50")}>
              {(isAdd || isDel) && <span className="sr-only">{isAdd ? "Added: " : "Removed: "}</span>}
              {text ? readable(plain(text)) : " "}
            </span>
          </div>
        );
      })}
    </div>
  );
}
