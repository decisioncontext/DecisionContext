import * as React from "react";
import { cn } from "@/lib/utils";

type BadgeTone =
  | "neutral"
  | "indigo"
  | "emerald"
  | "amber"
  | "rose"
  | "cyan"
  | "purple";

const toneClasses: Record<BadgeTone, string> = {
  neutral: "bg-zinc-100 text-zinc-700 dark:bg-white/[0.07] dark:text-zinc-300",
  indigo: "bg-brand-50 text-brand-800 dark:bg-brand-500/15 dark:text-brand-200",
  emerald: "bg-emerald-50 text-emerald-800 dark:bg-emerald-500/15 dark:text-emerald-200",
  amber: "bg-amber-50 text-amber-800 dark:bg-amber-500/15 dark:text-amber-200",
  rose: "bg-rose-50 text-rose-800 dark:bg-rose-500/15 dark:text-rose-200",
  cyan: "bg-sky-50 text-sky-800 dark:bg-sky-500/15 dark:text-sky-200",
  purple: "bg-blue-50 text-blue-800 dark:bg-blue-500/15 dark:text-blue-200",
};

export function Badge({
  children,
  tone = "neutral",
  className,
}: {
  children: React.ReactNode;
  tone?: BadgeTone;
  className?: string;
}) {
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1 rounded px-1.5 py-[3px] text-[11.5px] font-medium leading-none whitespace-nowrap",
        toneClasses[tone],
        className
      )}
    >
      {children}
    </span>
  );
}
