"use client";

import { useEffect, useState } from "react";
import {
  ArrowUpRight,
  Check,
  Copy,
  Mail,
  RefreshCw,
  Send,
  Webhook,
  X,
} from "lucide-react";
import { api } from "@/lib/api";
import { cn, count, formatRelativeTime } from "@/lib/utils";
import type {
  ExternalBridgeMessage,
  WorkNodeSummary,
  WorkspaceSettings,
} from "@/lib/types";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";

type BridgeTab = "log" | "intake" | "setup";

export function ExternalBridgeDrawer({
  open,
  onClose,
  actorOverride,
  workNodes,
  onRouted,
  onJumpToNode,
}: {
  open: boolean;
  onClose: () => void;
  actorOverride: string | null;
  workNodes: WorkNodeSummary[];
  onRouted: () => Promise<void>;
  onJumpToNode: (nodeId: string) => void;
}) {
  const [tab, setTab] = useState<BridgeTab>("log");
  const [messages, setMessages] = useState<ExternalBridgeMessage[]>([]);
  const [settings, setSettings] = useState<WorkspaceSettings | null>(null);

  const [channel, setChannel] = useState("email");
  const [sender, setSender] = useState("");
  const [subject, setSubject] = useState("");
  const [body, setBody] = useState("");
  const [preferredNodeId, setPreferredNodeId] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [syncingImap, setSyncingImap] = useState(false);
  const [testingSmtp, setTestingSmtp] = useState(false);
  const [lastResult, setLastResult] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [copiedKey, setCopiedKey] = useState<string | null>(null);

  const nodeMap = new Map(workNodes.map((n) => [n.id, n]));

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  useEffect(() => {
    if (!open) return;
    setErrorMsg(null);
    api.listBridgeMessages(actorOverride).then(setMessages).catch(() => {});
    api.getSettings(actorOverride).then(setSettings).catch(() => {});
  }, [open, actorOverride]);

  if (!open) return null;

  const origin =
    typeof window !== "undefined" ? window.location.origin : "http://127.0.0.1:3001";
  const webhookUrl = `${origin}${
    settings?.webhook_url_path || "/api/bridge/webhook/vektor-labs"
  }`;

  const curlExample = `curl -X POST "${webhookUrl}" \\
  -H "Content-Type: application/json" \\
  -H "X-Bridge-Secret: YOUR_WEBHOOK_SECRET" \\
  -d '{"from":"customer@company.com","subject":"Production latency report","text":"Observed elevated P99 delay in us-east-1."}'`;

  const copyText = (key: string, text: string) => {
    navigator.clipboard?.writeText(text).catch(() => {});
    setCopiedKey(key);
    setTimeout(() => setCopiedKey(null), 1800);
  };

  const handleIngest = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!sender.trim() || !subject.trim() || !body.trim()) return;
    setSubmitting(true);
    setLastResult(null);
    setErrorMsg(null);
    try {
      const res = await api.ingestInboundBridge(actorOverride, {
        channel,
        external_from: sender.trim(),
        subject: subject.trim(),
        raw_body: body.trim(),
        preferred_node_id: preferredNodeId || null,
      });
      const updated = await api.listBridgeMessages(actorOverride);
      setMessages(updated);
      setSender("");
      setSubject("");
      setBody("");
      setPreferredNodeId("");
      setLastResult(
        res.routed_node
          ? `Added to "${res.routed_node.title}"`
          : "No project matches this email. Choose one below."
      );
      setTab("log");
      await onRouted();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to route message");
    } finally {
      setSubmitting(false);
    }
  };

  const handleRoute = async (msg: ExternalBridgeMessage, nodeId: string) => {
    if (!nodeId) return;
    setSubmitting(true);
    setErrorMsg(null);
    try {
      await api.routeBridgeMessage(actorOverride, msg.id, nodeId);
      setMessages(await api.listBridgeMessages(actorOverride));
      setLastResult(`Added to "${nodeMap.get(nodeId)?.title}"`);
      await onRouted();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Could not add it to the project");
    } finally {
      setSubmitting(false);
    }
  };

  const handleSyncImap = async () => {
    setSyncingImap(true);
    setErrorMsg(null);
    setLastResult(null);
    try {
      const res = await api.syncImap(actorOverride);
      const updated = await api.listBridgeMessages(actorOverride);
      setMessages(updated);
      setLastResult(
        res.synced_count > 0
          ? `Got ${count(res.synced_count, "new email")}.`
          : "IMAP inbox checked — no unseen messages."
      );
      await onRouted();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "IMAP sync failed");
    } finally {
      setSyncingImap(false);
    }
  };

  const handleTestSmtp = async () => {
    setTestingSmtp(true);
    setErrorMsg(null);
    setLastResult(null);
    try {
      const res = await api.testSmtp(actorOverride);
      if (res.ok) {
        setLastResult(res.message || "SMTP connection verified.");
      } else {
        setErrorMsg(res.message || "SMTP check failed.");
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "SMTP test failed");
    } finally {
      setTestingSmtp(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex justify-end bg-black/55 backdrop-blur-md" onClick={onClose}>
      <div onClick={(e) => e.stopPropagation()} className="flex h-full w-full max-w-xl flex-col border-l border-zinc-200/80 dark:border-white/[0.09] bg-surface-1 shadow-2xl">
        <div className="flex items-center justify-between border-b border-zinc-200/70 dark:border-white/[0.07] px-6 py-4">
          <div>
            <h3 className="flex items-center gap-2 text-sm font-semibold text-zinc-950 dark:text-zinc-100">
              <Mail className="h-4 w-4 text-brand-400" />
              Email from outside
            </h3>
            <p className="mt-0.5 text-xs text-zinc-500">
              Emails from outside land in the right project, where your team can answer them.
            </p>
          </div>
          <div className="flex items-center gap-2">
            <Button
              size="xs"
              variant="secondary"
              disabled={syncingImap}
              onClick={handleSyncImap}
              title="Fetch unseen emails from configured IMAP inbox"
            >
              <RefreshCw
                className={cn("h-3 w-3", syncingImap && "animate-spin")}
              />
              {syncingImap ? "Syncing..." : "Sync IMAP"}
            </Button>
            <button
              onClick={onClose}
              aria-label="Close email"
              className="rounded-lg p-1.5 text-zinc-400 hover:bg-zinc-900/[0.05] dark:hover:bg-white/[0.06] hover:text-zinc-700 dark:hover:text-zinc-200 transition-colors"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        {/* Navigation Tabs */}
        <div className="flex items-center gap-1 border-b border-zinc-200/70 dark:border-white/[0.06] px-6 py-2.5 bg-zinc-50/40 dark:bg-white/[0.015]">
          {(
            [
              ["log", `Activity Log (${messages.length})`],
              ["intake", "Forward / Intake"],
              ["setup", "Email & Webhooks"],
            ] as [BridgeTab, string][]
          ).map(([key, label]) => (
            <button
              key={key}
              onClick={() => setTab(key)}
              className={cn(
                "rounded-full px-3 py-1 text-xs font-medium transition-colors",
                tab === key
                  ? "bg-zinc-900/[0.07] dark:bg-white/[0.09] text-zinc-950 dark:text-white"
                  : "text-zinc-500 hover:text-zinc-900 dark:hover:text-zinc-200"
              )}
            >
              {label}
            </button>
          ))}
        </div>

        <div className="flex-1 overflow-y-auto p-6 space-y-4">
          {lastResult && (
            <div className="rounded-lg border border-emerald-500/25 bg-emerald-500/10 px-3.5 py-2.5 text-xs text-emerald-700 dark:text-emerald-300">
              {lastResult}
            </div>
          )}

          {errorMsg && (
            <div className="rounded-lg border border-rose-500/25 bg-rose-500/10 px-3.5 py-2.5 text-xs text-rose-700 dark:text-rose-300">
              {errorMsg}
            </div>
          )}

          {tab === "log" && (
            <div className="space-y-2.5">
              {messages.length === 0 ? (
                <div className="rounded-xl border border-dashed border-zinc-300/70 dark:border-white/[0.1] p-8 text-center text-xs text-zinc-500">
                  No emails yet. Connect your inbox in Settings, or paste one in under Forward / Intake.
                </div>
              ) : (
                messages.map((msg) => {
                  const targetNode = msg.routed_work_node_id
                    ? nodeMap.get(msg.routed_work_node_id)
                    : undefined;
                  return (
                    <div
                      key={msg.id}
                      className="rounded-xl border border-zinc-200/80 dark:border-white/[0.07] bg-zinc-50/40 dark:bg-white/[0.02] p-4 text-xs space-y-2"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex items-center gap-1.5">
                          <Badge
                            tone={msg.direction === "inbound" ? "amber" : "cyan"}
                          >
                            {msg.direction === "inbound" ? "Received" : "Sent"}
                          </Badge>
                          {msg.direction === "inbound" && !msg.routed_work_node_id && (
                            <Badge tone="amber">Needs a project</Badge>
                          )}
                        </div>
                        <span className="text-[10.5px] text-zinc-400">
                          {formatRelativeTime(msg.created_at)}
                        </span>
                      </div>
                      <div className="font-semibold text-zinc-950 dark:text-zinc-100">
                        {msg.subject}
                      </div>
                      <div className="text-[11px] text-zinc-500 font-mono">
                        {msg.external_from}
                        {msg.external_to && ` → ${msg.external_to}`}
                      </div>
                      <p className="text-zinc-600 dark:text-zinc-300 line-clamp-3">
                        {msg.raw_body}
                      </p>
                      {msg.direction === "inbound" && !msg.routed_work_node_id && workNodes.length > 0 && (
                        <select
                          aria-label={`Project for "${msg.subject}"`}
                          value=""
                          disabled={submitting}
                          onChange={(e) => void handleRoute(msg, e.target.value)}
                          className="h-9 w-full rounded-lg border border-zinc-200/80 dark:border-white/[0.08] bg-surface-0 px-3 text-zinc-900 dark:text-zinc-100"
                        >
                          <option value="">Choose the project it belongs to…</option>
                          {workNodes.map((n) => (
                            <option key={n.id} value={n.id}>
                              {n.title}
                            </option>
                          ))}
                        </select>
                      )}
                      {targetNode && (
                        <button
                          onClick={() => {
                            onJumpToNode(targetNode.id);
                            onClose();
                          }}
                          className="inline-flex items-center gap-1 text-[11px] font-medium text-brand-400 hover:underline"
                        >
                          Open {targetNode.title}
                          <ArrowUpRight className="h-3 w-3" />
                        </button>
                      )}
                    </div>
                  );
                })
              )}
            </div>
          )}

          {tab === "intake" && (
            <form onSubmit={handleIngest} className="space-y-3.5 text-xs">
              <div className="grid grid-cols-2 gap-2.5">
                <div>
                  <label className="block font-medium text-zinc-700 dark:text-zinc-300 mb-1.5">
                    Channel
                  </label>
                  <select
                    value={channel}
                    onChange={(e) => setChannel(e.target.value)}
                    className="h-9 w-full rounded-lg border border-zinc-200/80 dark:border-white/[0.08] bg-surface-0 px-3 text-zinc-900 dark:text-zinc-100"
                  >
                    <option value="email">Email</option>
                    <option value="webhook">Webhook</option>
                    <option value="vendor_alert">Vendor Alert</option>
                  </select>
                </div>
                <div>
                  <label className="block font-medium text-zinc-700 dark:text-zinc-300 mb-1.5">
                    Routing Target
                  </label>
                  <select
                    value={preferredNodeId}
                    onChange={(e) => setPreferredNodeId(e.target.value)}
                    className="h-9 w-full rounded-lg border border-zinc-200/80 dark:border-white/[0.08] bg-surface-0 px-3 text-zinc-900 dark:text-zinc-100"
                  >
                    <option value="">Auto-route via AI Classifier</option>
                    {workNodes.map((n) => (
                      <option key={n.id} value={n.id}>
                        {n.title}
                      </option>
                    ))}
                  </select>
                </div>
              </div>

              <div>
                <label className="block font-medium text-zinc-700 dark:text-zinc-300 mb-1.5">
                  From
                </label>
                <input
                  required
                  value={sender}
                  onChange={(e) => setSender(e.target.value)}
                  placeholder="sender@domain.com"
                  className="h-9 w-full rounded-lg border border-zinc-200/80 dark:border-white/[0.08] bg-surface-0 px-3 text-zinc-900 dark:text-zinc-100 focus:border-brand-500/60 focus:outline-hidden"
                />
              </div>

              <div>
                <label className="block font-medium text-zinc-700 dark:text-zinc-300 mb-1.5">
                  Subject
                </label>
                <input
                  required
                  value={subject}
                  onChange={(e) => setSubject(e.target.value)}
                  placeholder="Message subject"
                  className="h-9 w-full rounded-lg border border-zinc-200/80 dark:border-white/[0.08] bg-surface-0 px-3 text-zinc-900 dark:text-zinc-100 focus:border-brand-500/60 focus:outline-hidden"
                />
              </div>

              <div>
                <label className="block font-medium text-zinc-700 dark:text-zinc-300 mb-1.5">
                  Message Body
                </label>
                <textarea
                  required
                  rows={5}
                  value={body}
                  onChange={(e) => setBody(e.target.value)}
                  placeholder="Paste external email or alert payload..."
                  className="w-full rounded-lg border border-zinc-200/80 dark:border-white/[0.08] bg-surface-0 p-3 text-zinc-900 dark:text-zinc-100 focus:border-brand-500/60 focus:outline-hidden"
                />
              </div>

              <div className="flex justify-end pt-1">
                <Button type="submit" variant="primary" disabled={submitting}>
                  <Send className="h-3.5 w-3.5" />
                  {submitting ? "Routing..." : "Ingest & Route"}
                </Button>
              </div>
            </form>
          )}

          {tab === "setup" && (
            <div className="space-y-4 text-xs">
              <div className="rounded-xl border border-zinc-200/80 dark:border-white/[0.08] bg-zinc-50/40 dark:bg-white/[0.02] p-4 space-y-3">
                <div className="flex items-center justify-between">
                  <span className="flex items-center gap-1.5 font-semibold text-zinc-950 dark:text-zinc-100">
                    <Webhook className="h-3.5 w-3.5 text-brand-400" />
                    Inbound Webhook Endpoint
                  </span>
                  <Badge tone={settings?.webhook_secret_enabled ? "emerald" : "neutral"}>
                    {settings?.webhook_secret_enabled
                      ? "X-Bridge-Secret Protected"
                      : "Off until a secret is set"}
                  </Badge>
                </div>
                <p className="text-zinc-500">
                  {!settings?.webhook_secret_enabled &&
                    "An admin sets the webhook secret in Workspace Settings, Email. "}
                  Connect SendGrid Inbound Parse, Postmark, Mailgun, or internal alerting webhooks to ingest messages directly into your Work Node graph:
                </p>
                <div className="flex items-center gap-2 rounded-lg border border-zinc-200/80 dark:border-white/[0.08] bg-surface-1 px-3 py-2 font-mono text-[11px]">
                  <span className="truncate flex-1 text-zinc-800 dark:text-zinc-200">
                    {webhookUrl}
                  </span>
                  <button
                    onClick={() => copyText("url", webhookUrl)}
                    className="text-zinc-400 hover:text-brand-400"
                    title="Copy Webhook URL"
                  >
                    {copiedKey === "url" ? (
                      <Check className="h-3.5 w-3.5 text-emerald-500" />
                    ) : (
                      <Copy className="h-3.5 w-3.5" />
                    )}
                  </button>
                </div>

                <div className="relative rounded-lg border border-white/[0.08] bg-zinc-950 p-3.5 font-mono text-[11px] text-zinc-300 overflow-x-auto">
                  <pre className="whitespace-pre-wrap">{curlExample}</pre>
                  <button
                    onClick={() => copyText("curl", curlExample)}
                    className="absolute top-2.5 right-2.5 rounded-md bg-white/[0.08] p-1 text-zinc-400 hover:text-white"
                    title="Copy curl command"
                  >
                    {copiedKey === "curl" ? (
                      <Check className="h-3 w-3 text-emerald-400" />
                    ) : (
                      <Copy className="h-3 w-3" />
                    )}
                  </button>
                </div>
              </div>

              <div className="rounded-xl border border-zinc-200/80 dark:border-white/[0.08] bg-zinc-50/40 dark:bg-white/[0.02] p-4 space-y-2.5">
                <div className="flex items-center justify-between">
                  <span className="font-semibold text-zinc-950 dark:text-zinc-100">
                    Outbound SMTP Delivery
                  </span>
                  <Badge tone={settings?.smtp_configured ? "emerald" : "amber"}>
                    {settings?.smtp_configured ? "SMTP Configured" : "Not Configured"}
                  </Badge>
                </div>
                <p className="text-zinc-500">
                  {settings?.smtp_configured
                    ? `Sending outbound replies via ${settings.smtp_host}:${settings.smtp_port} (${settings.smtp_from || settings.smtp_user}).`
                    : "Configure SMTP credentials in Workspace Settings, Email to dispatch real outbound email replies."}
                </p>
                <div className="flex justify-end">
                  <Button
                    size="xs"
                    variant="secondary"
                    disabled={testingSmtp}
                    onClick={handleTestSmtp}
                  >
                    {testingSmtp ? "Testing..." : "Test SMTP Connection"}
                  </Button>
                </div>
              </div>

              <div className="rounded-xl border border-zinc-200/80 dark:border-white/[0.08] bg-zinc-50/40 dark:bg-white/[0.02] p-4 space-y-2.5">
                <div className="flex items-center justify-between">
                  <span className="font-semibold text-zinc-950 dark:text-zinc-100">
                    Inbound IMAP Polling
                  </span>
                  <Badge tone={settings?.imap_configured ? "emerald" : "amber"}>
                    {settings?.imap_configured ? "IMAP Configured" : "Not Configured"}
                  </Badge>
                </div>
                <p className="text-zinc-500">
                  {settings?.imap_configured
                    ? `Connected to ${settings.imap_host}:${settings.imap_port} as ${settings.imap_user}.`
                    : "Configure IMAP credentials in Workspace Settings, Email to sync unseen emails."}
                </p>
                <div className="flex justify-end">
                  <Button
                    size="xs"
                    variant="secondary"
                    disabled={syncingImap}
                    onClick={handleSyncImap}
                  >
                    <RefreshCw
                      className={cn("h-3 w-3", syncingImap && "animate-spin")}
                    />
                    {syncingImap ? "Syncing..." : "Sync IMAP Inbox Now"}
                  </Button>
                </div>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
