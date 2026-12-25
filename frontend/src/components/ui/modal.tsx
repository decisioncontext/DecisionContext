"use client";

import { useEffect, useId, useRef } from "react";
import { X } from "lucide-react";
import { cn } from "@/lib/utils";

export function Modal({
  open,
  onClose,
  title,
  subtitle,
  children,
  maxWidth = "max-w-2xl",
}: {
  open: boolean;
  onClose: () => void;
  title: string;
  subtitle?: string;
  children: React.ReactNode;
  maxWidth?: string;
}) {
  const titleId = useId();
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  const dialogRef = useRef<HTMLDivElement>(null);
  const cameFrom = useRef<Element | null>(null);
  // Read while rendering: by the time effects run, an autoFocus field already has the focus.
  if (open && !cameFrom.current && typeof document !== "undefined") {
    cameFrom.current = document.activeElement;
  }
  useEffect(() => {
    if (!open) return;
    const dialog = dialogRef.current;
    if (dialog && !dialog.contains(document.activeElement)) {
      // On a touch screen, focusing a field would open the keyboard over the dialog.
      const field = window.matchMedia("(pointer: coarse)").matches
        ? null
        : dialog.querySelector<HTMLElement>(
            "input:not([type=hidden]):not([type=file]):not(:disabled), textarea:not(:disabled), select:not(:disabled)"
          );
      (field || dialog).focus();
    }
    return () => {
      const back = cameFrom.current;
      cameFrom.current = null;
      if (back instanceof HTMLElement && back.isConnected) back.focus();
    };
  }, [open]);

  const keepFocusInside = (e: React.KeyboardEvent) => {
    if (e.key !== "Tab" || !dialogRef.current) return;
    const items = [
      ...dialogRef.current.querySelectorAll<HTMLElement>(
        "a[href], button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled), [tabindex='0']"
      ),
    ].filter((el) => el.offsetParent !== null);
    const edge = e.shiftKey ? items[0] : items[items.length - 1];
    if (document.activeElement === edge || (e.shiftKey && document.activeElement === dialogRef.current)) {
      e.preventDefault();
      (e.shiftKey ? items[items.length - 1] : items[0])?.focus();
    }
  };

  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-50 flex items-start justify-center bg-zinc-950/40 dark:bg-black/60 p-4 pt-[10vh] overflow-y-auto"
      onClick={onClose}
    >
      <div
        role="dialog"
        ref={dialogRef}
        tabIndex={-1}
        onKeyDown={keepFocusInside}
        aria-modal="true"
        aria-labelledby={titleId}
        className={cn(
          "w-full rounded-xl outline-hidden border border-zinc-200/80 dark:border-white/[0.09] bg-surface-1 shadow-[0_24px_60px_-12px_rgba(19,22,21,0.35)] overflow-hidden text-zinc-900 dark:text-zinc-100",
          maxWidth
        )}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start justify-between border-b border-zinc-200/70 dark:border-white/[0.07] px-5 py-4">
          <div>
            <h3 id={titleId} className="text-[15px] font-semibold text-zinc-950 dark:text-zinc-100">
              {title}
            </h3>
            {subtitle && (
              <p className="mt-0.5 text-[13px] text-zinc-500 dark:text-zinc-400">
                {subtitle}
              </p>
            )}
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1.5 text-zinc-400 hover:bg-zinc-900/[0.05] dark:hover:bg-white/[0.06] hover:text-zinc-700 dark:hover:text-zinc-200 transition-colors"
            aria-label="Close dialog"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
        <div className="p-5">{children}</div>
      </div>
    </div>
  );
}
