"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { EditorContent, useEditor } from "@tiptap/react";
import StarterKit from "@tiptap/starter-kit";
import Placeholder from "@tiptap/extension-placeholder";
import TaskList from "@tiptap/extension-task-list";
import TaskItem from "@tiptap/extension-task-item";
import Image from "@tiptap/extension-image";
import { Table } from "@tiptap/extension-table";
import { TableRow } from "@tiptap/extension-table-row";
import { TableCell } from "@tiptap/extension-table-cell";
import { TableHeader } from "@tiptap/extension-table-header";
import {
  Bold,
  CheckSquare,
  Code,
  Heading1,
  Heading2,
  Italic,
  List,
  ListOrdered,
  Quote,
  Redo2,
  Save,
  Bot,
  Undo2,
} from "lucide-react";
import { createMarkdownWriter, markdownToHtml } from "@/lib/specMarkdown";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";

/** Keeps `| ---: |` alignment, which the stock table cells drop. */
const align = {
  default: null,
  parseHTML: (el: HTMLElement) => el.getAttribute("align"),
  renderHTML: (attrs: Record<string, unknown>) => (attrs.align ? { align: attrs.align } : {}),
};
const AlignedCell = TableCell.extend({
  addAttributes() {
    return { ...this.parent?.(), align };
  },
});
const AlignedHeader = TableHeader.extend({
  addAttributes() {
    return { ...this.parent?.(), align };
  },
});

/** What the editor's text started from, so the server can merge what others saved meanwhile. */
export interface SpecBase {
  markdown: string;
  version: number | null;
}

/**
 * Unsaved text per node. The editor unmounts when someone looks at another tab or node;
 * without this their typing would be gone when they come back.
 */
const drafts = new Map<string, { html: string; base: SpecBase }>();
export const clearSpecDrafts = () => drafts.clear();

export function RichSpecEditor({
  nodeId,
  markdown,
  specVersion,
  onCommit,
  onDraftWithAi,
}: {
  nodeId: string;
  markdown: string;
  specVersion: number;
  onCommit: (nextMarkdown: string, base: SpecBase) => Promise<void>;
  onDraftWithAi: (brief: string) => Promise<void>;
}) {
  const [dirty, setDirty] = useState(() => drafts.has(nodeId));
  const [saveError, setSaveError] = useState<{ message: string; conflict: boolean } | null>(null);
  const baseRef = useRef<SpecBase | null>(drafts.get(nodeId)?.base ?? null);
  const editsRef = useRef(0);
  const [saving, setSaving] = useState(false);
  const [draftOpen, setDraftOpen] = useState(false);
  const [brief, setBrief] = useState("");
  const [drafting, setDrafting] = useState(false);

  const toMarkdown = useMemo(createMarkdownWriter, []);

  const editor = useEditor({
    immediatelyRender: false,
    shouldRerenderOnTransaction: true, // the toolbar shows what the cursor is in
    extensions: [
      StarterKit.configure({
        heading: { levels: [1, 2, 3] },
        link: { openOnClick: false },
        // Markdown has no underline, and an extra last paragraph would count as a change.
        underline: false,
        trailingNode: false,
      }),
      Placeholder.configure({
        placeholder:
          "Write what this is about, what you need, and what you decided",
      }),
      TaskList,
      TaskItem.configure({ nested: true }),
      Image.configure({ inline: true }),
      Table,
      TableRow,
      AlignedHeader,
      AlignedCell,
    ],
    content: drafts.get(nodeId)?.html ?? markdownToHtml(markdown),
    editorProps: {
      attributes: {
        class:
          "prose prose-sm dark:prose-invert max-w-none px-6 py-5 text-[13.5px] leading-relaxed focus:outline-hidden",
      },
    },
    onUpdate: ({ editor: current }) => {
      editsRef.current += 1;
      setDirty(true);
      drafts.set(nodeId, {
        html: current.getHTML(),
        base: baseRef.current ?? { markdown, version: specVersion },
      });
    },
  });

  useEffect(() => {
    if (!editor || dirty) return;
    const currentMd = toMarkdown(editor.getHTML()).trim();
    if (currentMd !== markdown.trim()) {
      editor.commands.setContent(markdownToHtml(markdown), { emitUpdate: false });
    }
    // The base is the text as this editor writes it, so only real edits count as changes.
    baseRef.current = {
      markdown: toMarkdown(editor.getHTML()),
      version: specVersion,
    };
  }, [markdown, specVersion, editor, dirty, toMarkdown]);

  // Closing the browser tab would lose unsaved text.
  useEffect(() => {
    if (!dirty) return;
    const warn = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  const discard = () => {
    drafts.delete(nodeId);
    setSaveError(null);
    setDirty(false);
  };

  const handleSave = async (overwrite = false) => {
    if (!editor || saving) return;
    setSaving(true);
    setSaveError(null);
    const editsAtSave = editsRef.current;
    const nextMd = toMarkdown(editor.getHTML());
    const base = baseRef.current ?? { markdown, version: specVersion };
    try {
      await onCommit(nextMd, overwrite ? { markdown, version: specVersion } : base);
      if (editsRef.current === editsAtSave) {
        discard();
      } else {
        // Typed on while saving: keep that text, now based on what was just saved.
        baseRef.current = { markdown: nextMd, version: null };
      }
    } catch (err) {
      setSaveError({
        message: err instanceof Error ? err.message : "Could not save",
        conflict: (err as { status?: number }).status === 409,
      });
    } finally {
      setSaving(false);
    }
  };

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "s" && dirty) {
        e.preventDefault();
        handleSave();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  if (!editor) return null;

  const ToolBtn = ({
    active,
    onClick,
    title,
    children,
  }: {
    active?: boolean;
    onClick: () => void;
    title: string;
    children: React.ReactNode;
  }) => (
    <button
      type="button"
      onClick={onClick}
      title={title}
      className={cn(
        "rounded-lg p-1.5 text-zinc-500 hover:bg-zinc-900/[0.05] dark:hover:bg-white/[0.06] hover:text-zinc-950 dark:hover:text-zinc-100 transition-colors",
        active && "bg-brand-500/12 text-brand-500 dark:text-brand-300"
      )}
    >
      {children}
    </button>
  );

  return (
    <section className="rounded-xl border border-zinc-200/80 dark:border-white/[0.07] bg-zinc-50/40 dark:bg-surface-2/60 overflow-hidden">
      {/* Minimal Formatting Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-zinc-200/70 dark:border-white/[0.06] px-4 py-2">
        <div className="flex flex-wrap items-center gap-0.5">
          <ToolBtn
            title="Heading 1"
            active={editor.isActive("heading", { level: 1 })}
            onClick={() => editor.chain().focus().toggleHeading({ level: 1 }).run()}
          >
            <Heading1 className="h-3.5 w-3.5" />
          </ToolBtn>
          <ToolBtn
            title="Heading 2"
            active={editor.isActive("heading", { level: 2 })}
            onClick={() => editor.chain().focus().toggleHeading({ level: 2 }).run()}
          >
            <Heading2 className="h-3.5 w-3.5" />
          </ToolBtn>
          <div className="mx-1.5 h-3.5 w-px bg-zinc-200 dark:bg-white/[0.08]" />
          <ToolBtn
            title="Bold"
            active={editor.isActive("bold")}
            onClick={() => editor.chain().focus().toggleBold().run()}
          >
            <Bold className="h-3.5 w-3.5" />
          </ToolBtn>
          <ToolBtn
            title="Italic"
            active={editor.isActive("italic")}
            onClick={() => editor.chain().focus().toggleItalic().run()}
          >
            <Italic className="h-3.5 w-3.5" />
          </ToolBtn>
          <ToolBtn
            title="Inline Code"
            active={editor.isActive("code")}
            onClick={() => editor.chain().focus().toggleCode().run()}
          >
            <Code className="h-3.5 w-3.5" />
          </ToolBtn>
          <div className="mx-1.5 h-3.5 w-px bg-zinc-200 dark:bg-white/[0.08]" />
          <ToolBtn
            title="Bullet List"
            active={editor.isActive("bulletList")}
            onClick={() => editor.chain().focus().toggleBulletList().run()}
          >
            <List className="h-3.5 w-3.5" />
          </ToolBtn>
          <ToolBtn
            title="Ordered List"
            active={editor.isActive("orderedList")}
            onClick={() => editor.chain().focus().toggleOrderedList().run()}
          >
            <ListOrdered className="h-3.5 w-3.5" />
          </ToolBtn>
          <ToolBtn
            title="Checklist"
            active={editor.isActive("taskList")}
            onClick={() => editor.chain().focus().toggleTaskList().run()}
          >
            <CheckSquare className="h-3.5 w-3.5" />
          </ToolBtn>
          <ToolBtn
            title="Blockquote"
            active={editor.isActive("blockquote")}
            onClick={() => editor.chain().focus().toggleBlockquote().run()}
          >
            <Quote className="h-3.5 w-3.5" />
          </ToolBtn>
          <div className="mx-1.5 h-3.5 w-px bg-zinc-200 dark:bg-white/[0.08]" />
          <ToolBtn
            title="Undo"
            onClick={() => editor.chain().focus().undo().run()}
          >
            <Undo2 className="h-3.5 w-3.5" />
          </ToolBtn>
          <ToolBtn
            title="Redo"
            onClick={() => editor.chain().focus().redo().run()}
          >
            <Redo2 className="h-3.5 w-3.5" />
          </ToolBtn>
        </div>

        <div className="flex items-center gap-2">
          <Button
            type="button"
            size="xs"
            variant="ghost"
            disabled={dirty}
            title={dirty ? "Save your changes first" : undefined}
            onClick={() => setDraftOpen(!draftOpen)}
          >
            <Bot className="h-3 w-3 text-brand-400" />
            Draft with AI
          </Button>
          {dirty ? (
            <Button
              type="button"
              size="xs"
              variant="emerald"
              disabled={saving}
              onClick={() => handleSave()}
            >
              <Save className="h-3 w-3" />
              {saving ? "Saving..." : `Save v${specVersion + 1}`}
            </Button>
          ) : (
            <span className="font-mono text-[10.5px] text-zinc-400 px-1.5">
              v{specVersion} saved
            </span>
          )}
        </div>
      </div>

      {saveError && (
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-2 border-b border-rose-500/30 bg-rose-500/10 px-4 py-2 text-xs text-rose-700 dark:text-rose-300"
        >
          <span>{saveError.message}</span>
          {saveError.conflict && (
            <span className="flex gap-2">
              <Button type="button" size="xs" variant="secondary" onClick={() => handleSave(true)}>
                Replace theirs with mine
              </Button>
              <Button type="button" size="xs" variant="secondary" onClick={discard}>
                Drop mine, show theirs
              </Button>
            </span>
          )}
        </div>
      )}

      {/* Inline AI Drafting Bar */}
      {draftOpen && (
        <form
          onSubmit={async (e) => {
            e.preventDefault();
            if (!brief.trim() || drafting) return;
            setDrafting(true);
            try {
              await onDraftWithAi(brief.trim());
              setDirty(false);
              setBrief("");
              setDraftOpen(false);
            } finally {
              setDrafting(false);
            }
          }}
          className="flex items-center gap-2 border-b border-zinc-200/70 dark:border-white/[0.06] bg-brand-500/[0.04] px-4 py-2.5 text-xs"
        >
          <Bot className="h-3.5 w-3.5 text-brand-400 shrink-0" />
          <input
            autoFocus
            value={brief}
            onChange={(e) => setBrief(e.target.value)}
            placeholder="Describe what to draft (e.g. 'Multi-region failover architecture with <95ms SLO')..."
            className="flex-1 bg-transparent text-zinc-900 dark:text-zinc-100 placeholder:text-zinc-400 focus:outline-hidden"
          />
          <Button type="submit" size="xs" variant="primary" disabled={drafting}>
            {drafting ? "Writing…" : "Write a draft"}
          </Button>
        </form>
      )}

      {/* Rich WYSIWYG Canvas */}
      <EditorContent editor={editor} />
    </section>
  );
}
