"use client";

import { useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { ArrowUpRight, Lock, Search, ShieldCheck, Bot } from "lucide-react";
import { api } from "@/lib/api";
import type { GuardrailQueryResponse, Participant } from "@/lib/types";
import { clearanceLabel } from "@/lib/utils";
import { Modal } from "@/components/ui/modal";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";

export function GuardrailQueryModal({
  open,
  onClose,
  actor,
  onJumpToNode,
}: {
  open: boolean;
  onClose: () => void;
  actor: Participant;
  onJumpToNode: (nodeId: string) => void;
}) {
  const [query, setQuery] = useState("");
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState<GuardrailQueryResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  const runQuery = async (qText: string) => {
    if (!qText.trim()) return;
    setLoading(true);
    setError(null);
    try {
      const res = await api.queryGraph(actor.id, qText.trim());
      setResult(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Query failed");
    } finally {
      setLoading(false);
    }
  };

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Ask about your projects"
      subtitle={`Permission-scoped retrieval for ${actor.name} (${clearanceLabel(
        actor.clearance_level
      )})`}
      maxWidth="max-w-2xl"
    >
      <div className="space-y-4">
        <form
          onSubmit={(e) => {
            e.preventDefault();
            runQuery(query);
          }}
          className="flex items-center gap-2 rounded-lg border border-border bg-surface-0 px-3 py-2 focus-within:border-[#5E6AD2]"
        >
          <Search className="h-4 w-4 text-zinc-400 shrink-0" />
          <input
            autoFocus
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Ask a question about your projects, tasks and decisions"
            className="flex-1 bg-transparent text-[13px] text-zinc-900 dark:text-zinc-100 placeholder:text-zinc-400 focus:outline-hidden"
          />
          <Button type="submit" size="sm" variant="primary" disabled={loading}>
            <Bot className="h-3.5 w-3.5" />
            {loading ? "Searching..." : "Ask"}
          </Button>
        </form>

        {error && (
          <div className="rounded-lg border border-rose-500/35 bg-rose-500/10 p-3 text-xs text-rose-700 dark:text-rose-300">
            {error}
          </div>
        )}

        {!result && !error && (
          <div className="rounded-lg border border-dashed border-border px-4 py-6 text-center text-xs text-zinc-500">
            Answers use only projects you can see, and show where each fact comes from.
          </div>
        )}

        {result && (
          <div className="space-y-3 border-t border-border pt-3">
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-border bg-surface-0 px-3 py-2 text-[11px]">
              <span className="flex items-center gap-1.5 font-medium text-emerald-700 dark:text-emerald-300">
                <ShieldCheck className="h-3.5 w-3.5" />
                Scoped to {result.security_audit.actor_name} (L
                {result.security_audit.clearance_level})
              </span>
              <div className="flex items-center gap-2 font-mono text-[10.5px] text-zinc-500">
                <span>
                  {result.security_audit.authorized_nodes}/
                  {result.security_audit.evaluated_nodes} nodes authorized
                </span>
                {result.security_audit.redacted_count > 0 && (
                  <Badge tone="amber">
                    <Lock className="h-2.5 w-2.5" />
                    {result.security_audit.redacted_count} Redacted
                  </Badge>
                )}
              </div>
            </div>

            <div className="prose prose-sm dark:prose-invert max-w-none rounded-lg border border-border bg-surface-0 p-4 text-[13px] leading-relaxed">
              <ReactMarkdown remarkPlugins={[remarkGfm]}>
                {result.answer}
              </ReactMarkdown>
            </div>

            {result.citations.length > 0 && (
              <div className="space-y-1.5">
                <div className="text-[12px] font-medium text-zinc-500">
                  Where this comes from
                </div>
                <div className="space-y-1.5">
                  {result.citations.map((cit, idx) => (
                    <button
                      key={`${cit.work_node_id}-${idx}`}
                      onClick={() => {
                        onJumpToNode(cit.work_node_id);
                        onClose();
                      }}
                      className="flex w-full items-start justify-between gap-3 rounded-lg border border-border bg-surface-0 p-2.5 text-left hover:border-[#5E6AD2]/50 transition-colors"
                    >
                      <div className="min-w-0">
                        <div className="flex items-center gap-2 text-xs font-medium text-[#5E6AD2] dark:text-[#96a0f5]">
                          <span>{cit.work_node_title}</span>
                          {cit.mutation_id && (
                            <span className="font-mono text-[10px] text-zinc-400">
                              {cit.mutation_id}
                            </span>
                          )}
                        </div>
                        <p className="mt-0.5 text-[11.5px] text-zinc-500 line-clamp-2">
                          {cit.excerpt}
                        </p>
                      </div>
                      <ArrowUpRight className="h-3.5 w-3.5 text-zinc-400 shrink-0 mt-0.5" />
                    </button>
                  ))}
                </div>
              </div>
            )}
          </div>
        )}
      </div>
    </Modal>
  );
}
