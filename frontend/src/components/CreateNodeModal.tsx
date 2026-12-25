"use client";

import { useState } from "react";
import type { NodeType, Priority, WorkNodeSummary } from "@/lib/types";
import { Modal } from "@/components/ui/modal";
import { Button } from "@/components/ui/button";

export function CreateNodeModal({
  open,
  onClose,
  existingNodes,
  onCreate,
}: {
  open: boolean;
  onClose: () => void;
  existingNodes: WorkNodeSummary[];
  onCreate: (payload: {
    title: string;
    node_type: NodeType;
    parent_id: string | null;
    priority: Priority;
    living_spec: string;
    access_policy: { min_clearance: number; required_scopes: string[] };
  }) => Promise<void>;
}) {
  const [title, setTitle] = useState("");
  const [nodeType, setNodeType] = useState<NodeType>("project");
  const [parentId, setParentId] = useState<string>("");
  const [priority, setPriority] = useState<Priority>("p2");
  const [clearance, setClearance] = useState<number>(1);
  const [spec, setSpec] = useState("");
  const [submitting, setSubmitting] = useState(false);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!title.trim()) return;
    setSubmitting(true);
    try {
      await onCreate({
        title: title.trim(),
        node_type: nodeType,
        parent_id: parentId || null,
        priority,
        living_spec: spec,
        access_policy: {
          min_clearance: clearance,
          required_scopes: clearance >= 4 ? ["executive"] : [],
        },
      });
      setTitle("");
      setSpec("");
      onClose();
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="New project"
      subtitle="Anything your team works on: a project, feature, client, incident or decision."
      maxWidth="max-w-lg"
    >
      <form onSubmit={handleSubmit} className="space-y-3.5 text-xs">
        <div>
          <label className="block font-medium text-zinc-700 dark:text-zinc-300 mb-1">
            Name
          </label>
          <input
            required
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            placeholder="e.g. New checkout page"
            className="w-full rounded-lg border border-border bg-surface-0 px-3 py-2 text-zinc-900 dark:text-zinc-100 focus:border-[#5E6AD2] focus:outline-hidden"
          />
        </div>

        <div>
          <label className="block font-medium text-zinc-700 dark:text-zinc-300 mb-1">
            What is it about? (optional)
          </label>
          <textarea
            rows={4}
            value={spec}
            onChange={(e) => setSpec(e.target.value)}
            placeholder="What you want to achieve, and anything already decided"
            className="w-full rounded-lg border border-border bg-surface-0 px-3 py-2 text-[12.5px] text-zinc-900 dark:text-zinc-100 focus:border-[#5E6AD2] focus:outline-hidden"
          />
        </div>

        <div>
          <label className="block font-medium text-zinc-700 dark:text-zinc-300 mb-1">
            Who can see it
          </label>
          <select
            value={clearance}
            onChange={(e) => setClearance(Number(e.target.value))}
            className="w-full rounded-lg border border-border bg-surface-0 px-2.5 py-2 text-zinc-900 dark:text-zinc-100 focus:outline-hidden"
          >
            <option value={1}>Everyone, contractors too</option>
            <option value={2}>Team, not contractors</option>
            <option value={3}>Core team</option>
            <option value={4}>Full access only</option>
          </select>
        </div>

        {/* Sensible defaults; most new projects never need these. */}
        <details className="group">
          <summary className="w-fit cursor-pointer text-[12.5px] font-medium text-zinc-600 dark:text-zinc-300 hover:text-zinc-950 dark:hover:text-white">
            More options
          </summary>
          <div className="mt-3 space-y-3.5">
        <div className="grid grid-cols-2 gap-2.5">
          <div>
            <label className="block font-medium text-zinc-700 dark:text-zinc-300 mb-1">
              Type
            </label>
            <select
              value={nodeType}
              onChange={(e) => setNodeType(e.target.value as NodeType)}
              className="w-full rounded-lg border border-border bg-surface-0 px-2.5 py-2 text-zinc-900 dark:text-zinc-100 focus:outline-hidden"
            >
              <option value="project">Project</option>
              <option value="feature">Feature</option>
              <option value="incident">Incident</option>
              <option value="client">Client</option>
              <option value="decision">Decision</option>
            </select>
          </div>
          <div>
            <label className="block font-medium text-zinc-700 dark:text-zinc-300 mb-1">
              Priority
            </label>
            <select
              value={priority}
              onChange={(e) => setPriority(e.target.value as Priority)}
              className="w-full rounded-lg border border-border bg-surface-0 px-2.5 py-2 text-zinc-900 dark:text-zinc-100 focus:outline-hidden"
            >
              <option value="p0">Urgent</option>
              <option value="p1">High</option>
              <option value="p2">Normal</option>
              <option value="p3">Low</option>
            </select>
          </div>
        </div>

        <div>
          <label className="block font-medium text-zinc-700 dark:text-zinc-300 mb-1">
            Part of (optional)
          </label>
          <select
            value={parentId}
            onChange={(e) => setParentId(e.target.value)}
            className="w-full rounded-lg border border-border bg-surface-0 px-2.5 py-2 text-zinc-900 dark:text-zinc-100 focus:outline-hidden"
          >
            <option value="">Nothing, it stands on its own</option>
            {existingNodes.map((n) => (
              <option key={n.id} value={n.id}>
                {n.title}
              </option>
            ))}
          </select>
        </div>
          </div>
        </details>

        <div className="flex justify-end gap-2 pt-2">
          <Button type="button" variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" variant="primary" disabled={submitting}>
            {submitting ? "Creating..." : "Create project"}
          </Button>
        </div>
      </form>
    </Modal>
  );
}
