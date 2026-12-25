"use client";

import { useMemo, useState } from "react";
import { Search } from "lucide-react";
import { cn } from "@/lib/utils";
import type { Participant } from "@/lib/types";

/** Most rows shown at once; past this, typing is faster than scrolling. */
const MAX_VISIBLE = 100;
const NONE: string[] = [];

export function SearchField({
  value,
  onChange,
  placeholder,
  className,
  autoFocus,
}: {
  value: string;
  onChange: (value: string) => void;
  placeholder: string;
  className?: string;
  autoFocus?: boolean;
}) {
  return (
    <div className={cn("relative", className)}>
      <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-zinc-400" />
      <input
        type="search"
        value={value}
        autoFocus={autoFocus}
        onChange={(e) => onChange(e.target.value)}
        // These fields sit inside forms: Enter must not submit them.
        onKeyDown={(e) => {
          if (e.key === "Enter") e.preventDefault();
        }}
        placeholder={placeholder}
        aria-label={placeholder}
        className="w-full rounded-lg border border-zinc-200 dark:border-white/[0.1] bg-white dark:bg-zinc-900 py-1.5 pl-8 pr-2.5 text-xs text-zinc-900 dark:text-zinc-100 outline-hidden focus:border-brand-500"
      />
    </div>
  );
}

/** Filter people by name, handle, title or email. `pinnedIds` (already chosen) always stay visible. */
export function usePeopleSearch(people: Participant[], pinnedIds: string[] = NONE) {
  const [query, setQuery] = useState("");
  const { visible, hiddenCount } = useMemo(() => {
    const words = query.trim().toLowerCase().split(/\s+/).filter(Boolean);
    const pinned = new Set(pinnedIds);
    const matches = people.filter((p) => {
      if (pinned.has(p.id)) return true;
      const text = `${p.name} @${p.handle} ${p.title || ""} ${p.email || ""}`.toLowerCase();
      return words.every((w) => text.includes(w));
    });
    const ordered = [
      ...matches.filter((p) => pinned.has(p.id)),
      ...matches.filter((p) => !pinned.has(p.id)),
    ];
    const limit = Math.max(MAX_VISIBLE, pinned.size);
    return {
      visible: ordered.slice(0, limit),
      hiddenCount: Math.max(0, ordered.length - limit),
    };
  }, [people, pinnedIds, query]);
  return { query, setQuery, visible, hiddenCount };
}

export function PeopleSearchNote({
  shown,
  hiddenCount,
}: {
  shown: number;
  hiddenCount: number;
}) {
  if (shown > 0 && hiddenCount === 0) return null;
  return (
    <p className="px-1 py-1.5 text-[11px] text-zinc-500">
      {shown === 0 ? "No one matches." : `${hiddenCount} more. Type a name to narrow the list.`}
    </p>
  );
}
