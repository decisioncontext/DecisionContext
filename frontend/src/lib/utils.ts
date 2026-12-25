import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

export function formatRelativeTime(iso: string | null | undefined): string {
  if (!iso) return "";
  const date = new Date(iso);
  const diffSec = Math.floor((Date.now() - date.getTime()) / 1000);
  if (Number.isNaN(diffSec) || diffSec < 0) return "just now";
  if (diffSec < 60) return "just now";
  const mins = Math.floor(diffSec / 60);
  if (mins < 60) return `${mins}m ago`;
  const hrs = Math.floor(mins / 60);
  if (hrs < 24) return `${hrs}h ago`;
  const days = Math.floor(hrs / 24);
  return `${days}d ago`;
}

/** `count(1, "task")` -> "1 task"; `count(3, "reply", "replies")` -> "3 replies". */
export function count(n: number, singular: string, plural = `${singular}s`): string {
  return `${n} ${n === 1 ? singular : plural}`;
}

/** Message text on one line, without Markdown marks and without the @agent call at its start. */
export function plainText(text: string, limit = 160): string {
  const flat = text
    .replace(/\[([^\]]+)\]\([^)]*\)/g, "$1")
    .replace(/[*`#>]/g, "")
    .replace(/^\s*@(synthesizer|planner)\b[\s,:]*/i, "")
    .replace(/\s+/g, " ")
    .trim();
  return flat.length <= limit ? flat : `${flat.slice(0, limit - 1).trimEnd()}…`;
}

export function initialsFor(name: string): string {
  const parts = name.trim().split(/\s+/);
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
  return (parts[0][0] + parts[parts.length - 1][0]).toUpperCase();
}

/** Mirrors the server rule in `routers/tasks.py:approve_task_gate`. */
export function canClearGates(p: {
  clearance_level: number;
  role: string;
  capabilities: string[];
}): boolean {
  return (
    p.clearance_level >= 3 ||
    p.role === "admin" ||
    p.role === "owner" ||
    p.capabilities.includes("approve_high_risk")
  );
}

export function clearanceLabel(level: number): string {
  switch (level) {
    case 4:
      return "Full access";
    case 3:
      return "Core team";
    case 2:
      return "Team";
    default:
      return "Limited access";
  }
}

const RELATION_WORDS: Record<string, [string, string]> = {
  blocks: ["blocks", "is blocked by"],
  depends_on: ["depends on", "is needed by"],
  informs: ["informs", "is informed by"],
  escalated_from: ["came from", "led to"],
  relates_to: ["is related to", "is related to"],
};

/** A link between projects in words, read from either end. */
export function relationWords(type: string, outgoing = true): string {
  return RELATION_WORDS[type]?.[outgoing ? 0 : 1] ?? type;
}
