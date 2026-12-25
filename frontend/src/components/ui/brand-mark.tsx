import { cn } from "@/lib/utils";

/** DecisionContext mark: a D that holds one point, standing for a decision with its context. */
export function BrandMark({ className }: { className?: string }) {
  return (
    <span
      aria-hidden
      className={cn(
        "inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-md",
        className
      )}
    >
      <svg viewBox="0 0 16 16" className="h-4 w-4" fill="none">
        <path d="M3.5 2.75h3.75a5.25 5.25 0 0 1 0 10.5H3.5z" stroke="currentColor" strokeWidth="1.75" strokeLinejoin="round" />
        <circle cx="7.25" cy="8" r="1.75" fill="currentColor" />
      </svg>
    </span>
  );
}
