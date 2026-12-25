"use client";

import { useEffect, useRef, useState } from "react";
import { ChevronDown } from "lucide-react";
import { cn } from "@/lib/utils";

export interface DropdownItem {
  value: string;
  label: string;
  sublabel?: string;
  badge?: string;
  leading?: React.ReactNode;
}

export function Dropdown({
  value,
  items,
  onSelect,
  trigger,
  align = "left",
  widthClass = "w-64",
  ariaLabel,
  triggerClass,
}: {
  value: string;
  items: DropdownItem[];
  onSelect: (value: string) => void;
  trigger?: React.ReactNode;
  align?: "left" | "right";
  widthClass?: string;
  ariaLabel?: string;
  /** Replaces the default button look of the trigger. */
  triggerClass?: string;
}) {
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const onPointerDown = (e: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    window.addEventListener("mousedown", onPointerDown);
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("mousedown", onPointerDown);
      window.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const current = items.find((i) => i.value === value);

  return (
    <div ref={rootRef} className="relative inline-block">
      <button
        type="button"
        aria-label={ariaLabel}
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
        className={
          triggerClass ??
          "inline-flex items-center gap-2 rounded-lg border border-zinc-200/90 dark:border-white/[0.08] bg-white dark:bg-white/[0.04] px-2.5 py-1.5 text-xs font-medium text-zinc-800 dark:text-zinc-200 hover:bg-zinc-100 dark:hover:bg-white/[0.08] transition-colors"
        }
      >
        {trigger || (
          <>
            {current?.leading}
            <span className="truncate">{current?.label || value}</span>
            <ChevronDown className="h-3.5 w-3.5 text-zinc-400" />
          </>
        )}
      </button>

      {open && (
        <div
          className={cn(
            "absolute z-50 mt-1.5 rounded-lg border border-zinc-200/80 dark:border-white/[0.09] bg-surface-1/95 backdrop-blur-xl p-1.5 shadow-2xl",
            align === "right" ? "right-0" : "left-0",
            widthClass
          )}
        >
          {items.map((item) => {
            const active = item.value === value;
            return (
              <button
                key={item.value}
                type="button"
                onClick={() => {
                  onSelect(item.value);
                  setOpen(false);
                }}
                className={cn(
                  "flex w-full items-center justify-between gap-2 rounded-lg px-2.5 py-1.5 text-left text-xs transition-colors",
                  active
                    ? "bg-brand-500/10 text-brand-700 dark:text-brand-300 font-medium"
                    : "text-zinc-700 dark:text-zinc-300 hover:bg-surface-2"
                )}
              >
                <span className="flex items-center gap-2 min-w-0">
                  {item.leading}
                  <span className="min-w-0">
                    <span className="block truncate">{item.label}</span>
                    {item.sublabel && (
                      <span className="block truncate text-[10.5px] text-zinc-500 dark:text-zinc-400">
                        {item.sublabel}
                      </span>
                    )}
                  </span>
                </span>
                {item.badge && (
                  <span className="shrink-0 rounded bg-surface-2 px-1.5 py-0.5 font-mono text-[10px] text-zinc-500 dark:text-zinc-400">
                    {item.badge}
                  </span>
                )}
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}
