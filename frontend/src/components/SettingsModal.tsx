"use client";

import { useEffect, useState, useMemo } from "react";
import {
  Bot,
  Check,
  Copy,
  Cpu,
  KeyRound,
  Link2,
  Mail,
  Plus,
  RefreshCw,
  RotateCcw,
  Trash2,
  Users,
  Wrench,
} from "lucide-react";
import { api } from "@/lib/api";
import { cn, count } from "@/lib/utils";
import type {
  AIProviderName,
  DeviceAgentClientType,
  DeviceAgentKey,
  DeviceAgentProvisioned,
  MCPToolDescriptor,
  Participant,
  ParticipantPatch,
  WorkspaceSettings,
} from "@/lib/types";
import { Modal } from "@/components/ui/modal";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { ParticipantAvatar } from "@/components/ui/avatar";
import { PeopleSearchNote, SearchField, usePeopleSearch } from "@/components/ui/people-search";

const AI_PROVIDERS: Record<
  AIProviderName,
  { label: string; hint: string; keyLabel: string; keyExample: string; modelExample: string; models: string[] }
> = {
  openrouter: {
    label: "OpenRouter",
    hint: "One key for models from many companies.",
    keyLabel: "OpenRouter API key",
    keyExample: "sk-or-v1-...",
    modelExample: "anthropic/claude-haiku-5.5",
    models: [
      "anthropic/claude-haiku-5.5",
      "anthropic/claude-sonnet-5.6",
      "openai/gpt-6-luna",
      "google/gemini-3.8-flash",
      "deepseek/deepseek-v4.1-flash",
    ],
  },
  bedrock: {
    label: "AWS Bedrock",
    hint: "Models in your own AWS account. Your account needs access to the model in this region.",
    keyLabel: "Bedrock API key",
    keyExample: "Created in the Amazon Bedrock console",
    modelExample: "global.anthropic.claude-haiku-5-5",
    models: ["global.anthropic.claude-haiku-5-5", "global.anthropic.claude-sonnet-5-6"],
  },
  custom: {
    label: "Your own server",
    hint: "Anything with an OpenAI-compatible API: OpenAI, Azure OpenAI, Ollama, vLLM or LiteLLM.",
    keyLabel: "API key (leave empty if the server has none)",
    keyExample: "Optional",
    modelExample: "The model's name on that server, or the Azure deployment name",
    models: [],
  },
};

type TabKey = "ai" | "email" | "team" | "mcp" | "devices" | "workspace" | "account";

const DEVICE_CLIENT_OPTIONS: {
  id: DeviceAgentClientType;
  label: string;
  hint: string;
}[] = [
  { id: "claude_code", label: "Claude Code", hint: "Anthropic CLI / Desktop MCP" },
  { id: "codex", label: "OpenAI Codex", hint: "Codex CLI (~/.codex/config.toml)" },
  { id: "cursor", label: "Cursor", hint: "IDE (.cursor/mcp.json)" },
  { id: "antigravity", label: "Antigravity", hint: "CLI and IDE (~/.gemini/config/mcp_config.json)" },
  { id: "gemini_cli", label: "Gemini CLI", hint: "CLI (~/.gemini/settings.json)" },
  { id: "copilot", label: "GitHub Copilot", hint: "CLI and VS Code (~/.copilot/mcp-config.json)" },
  { id: "opencode", label: "OpenCode", hint: "CLI (opencode.jsonc)" },
  { id: "cline", label: "Cline", hint: "CLI and VS Code (cline_mcp_settings.json)" },
  { id: "custom", label: "Custom / Stdio", hint: "mcp/decisioncontext_mcp.py or HTTP RPC" },
];

const AGENT_SCOPE_OPTIONS = [
  { id: "read", label: "Read Graph", desc: "Read accessible nodes & search" },
  { id: "write", label: "Write Tasks/Stream", desc: "Post updates & manage tasks" },
  { id: "propose", label: "Propose Spec", desc: "Submit spec diffs for human approval" },
];

type SnippetTabKey =
  | "connect"
  | "antigravity"
  | "copilot"
  | "opencode"
  | "cline"
  | "claude_cli"
  | "claude_json"
  | "codex"
  | "cursor"
  | "gemini"
  | "stdio"
  | "capture";

function PersonActions({
  person,
  actor,
  onUpdate,
  onResetLink,
}: {
  person: Participant;
  actor: Participant;
  onUpdate: (patch: ParticipantPatch) => void;
  onResetLink: () => void;
}) {
  if (person.clearance_level > actor.clearance_level) return null;
  if (person.role === "owner" && actor.role !== "owner") return null;
  return (
    <select
      value=""
      aria-label={`Manage ${person.name}`}
      onChange={(e) => {
        const v = e.target.value;
        if (v === "reset") onResetLink();
        else if (v === "restore") onUpdate({ is_active: true });
        else if (v === "remove") {
          const sure = window.confirm(
            `Remove ${person.name}? They are signed out at once and their agents stop working. What they wrote stays, and you can restore them later.`
          );
          if (sure) onUpdate({ is_active: false });
        } else if (v.startsWith("role:")) onUpdate({ role: v.slice(5) });
        else onUpdate({ clearance_level: Number(v) });
      }}
      className="h-7 w-24 rounded-md border border-zinc-200/80 dark:border-white/[0.08] bg-surface-1 px-1.5 text-[11px]"
    >
      <option value="" disabled>
        Manage
      </option>
      {person.is_active ? (
        <>
          <optgroup label="Access level">
            {[1, 2, 3, 4]
              .filter((l) => l <= actor.clearance_level && l !== person.clearance_level)
              .map((l) => (
                <option key={l} value={l}>
                  L{l}
                </option>
              ))}
          </optgroup>
          <optgroup label="Role">
            {["member", "contractor", "admin", ...(actor.role === "owner" ? ["owner"] : [])]
              .filter((r) => r !== person.role)
              .map((r) => (
                <option key={r} value={`role:${r}`}>
                  Make {r}
                </option>
              ))}
          </optgroup>
          <optgroup label="Account">
            <option value="reset">Password reset link</option>
            <option value="remove">Remove from workspace</option>
          </optgroup>
        </>
      ) : (
        <option value="restore">Restore</option>
      )}
    </select>
  );
}

export function SettingsModal({
  open,
  onClose,
  initialTab,
  actorOverride,
  currentActor,
  participants,
  mcpTools,
  onChanged,
}: {
  open: boolean;
  onClose: () => void;
  initialTab?: TabKey;
  actorOverride: string | null;
  currentActor: Participant;
  participants: Participant[];
  mcpTools: MCPToolDescriptor[];
  onChanged: (msg: string) => Promise<void>;
}) {
  const isAdmin =
    currentActor.role === "admin" ||
    currentActor.role === "owner" ||
    currentActor.clearance_level >= 4;
  const [tab, setTab] = useState<TabKey>(initialTab ?? "ai");
  const peopleFirst = useMemo(
    () => [...participants].sort((a, b) => Number(a.kind === "agent") - Number(b.kind === "agent")),
    [participants]
  );
  const teamSearch = usePeopleSearch(peopleFirst);
  const [settings, setSettings] = useState<WorkspaceSettings | null>(null);
  const [modelInput, setModelInput] = useState("");
  const [aiProvider, setAiProvider] = useState<AIProviderName>("openrouter");
  const [regionInput, setRegionInput] = useState("");
  const [baseUrlInput, setBaseUrlInput] = useState("");
  const [apiKeyInput, setApiKeyInput] = useState("");
  const [wsNameInput, setWsNameInput] = useState("");
  const [saving, setSaving] = useState(false);
  const [statusNotice, setStatusNotice] = useState<string | null>(null);
  const [statusError, setStatusError] = useState<string | null>(null);

  const [deviceAgents, setDeviceAgents] = useState<DeviceAgentKey[]>([]);
  const [agentName, setAgentName] = useState("");
  const [agentClientType, setAgentClientType] =
    useState<DeviceAgentClientType>("claude_code");
  const [agentDeviceLabel, setAgentDeviceLabel] = useState("");
  const [agentClearance, setAgentClearance] = useState(
    Math.min(2, Math.max(1, currentActor.clearance_level || 1))
  );
  const [agentScopes, setAgentScopes] = useState<string[]>([
    "read",
    "write",
    "propose",
  ]);
  const [provisionedAgent, setProvisionedAgent] =
    useState<DeviceAgentProvisioned | null>(null);
  const [snippetTab, setSnippetTab] = useState<SnippetTabKey>("connect");
  const [copiedField, setCopiedField] = useState<string | null>(null);
  const [submittingAgent, setSubmittingAgent] = useState(false);
  const [busyKeyId, setBusyKeyId] = useState<string | null>(null);

  const [smtpHost, setSmtpHost] = useState("");
  const [smtpPort, setSmtpPort] = useState(587);
  const [smtpUser, setSmtpUser] = useState("");
  const [smtpPassword, setSmtpPassword] = useState("");
  const [smtpFrom, setSmtpFrom] = useState("");
  const [imapHost, setImapHost] = useState("");
  const [imapPort, setImapPort] = useState(993);
  const [imapUser, setImapUser] = useState("");
  const [imapPassword, setImapPassword] = useState("");

  const [inviteEmail, setInviteEmail] = useState("");
  const [inviteRole, setInviteRole] = useState("member");
  const [inviteClearance, setInviteClearance] = useState(2);
  const [generatedInviteUrl, setGeneratedInviteUrl] = useState<string | null>(
    null
  );
  const [copiedInvite, setCopiedInvite] = useState(false);

  const [resetLink, setResetLink] = useState<{ name: string; url: string } | null>(null);
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");

  const [pKind, setPKind] = useState<"human" | "agent">("agent");
  const [pName, setPName] = useState("");
  const [pHandle, setPHandle] = useState("");
  const [pTitle, setPTitle] = useState("");
  const [pClearance, setPClearance] = useState(2);

  useEffect(() => {
    if (!open) return;
    setTab(initialTab ?? "ai");
    setStatusNotice(null);
    setStatusError(null);
    setProvisionedAgent(null);
    setResetLink(null);
    setCurrentPassword("");
    setNewPassword("");
    setAgentClearance(Math.min(2, Math.max(1, currentActor.clearance_level || 1)));
    api
      .getSettings(actorOverride)
      .then((s) => {
        setSettings(s);
        setAiProvider(s.ai.provider);
        setModelInput(s.ai.model);
        setRegionInput(s.ai.region);
        setBaseUrlInput(s.ai.custom_base_url);
        setWsNameInput(s.workspace_name);
        setApiKeyInput("");
        setSmtpHost(s.smtp_host || "");
        setSmtpPort(s.smtp_port || 587);
        setSmtpUser(s.smtp_user || "");
        setSmtpFrom(s.smtp_from || "");
        setSmtpPassword("");
        setImapHost(s.imap_host || "");
        setImapPort(s.imap_port || 993);
        setImapUser(s.imap_user || "");
        setImapPassword("");
      })
      .catch(() => {});
    api
      .listDeviceAgents(actorOverride)
      .then((list) => setDeviceAgents(list))
      .catch(() => setDeviceAgents([]));
  }, [open, initialTab, actorOverride, currentActor.clearance_level]);

  const toggleAgentScope = (scope: string) => {
    if (scope === "read") return; // Read is the baseline capability
    setAgentScopes((prev) =>
      prev.includes(scope) ? prev.filter((s) => s !== scope) : [...prev, scope]
    );
  };

  const defaultSnippetForClient = (
    clientType: DeviceAgentClientType | string
  ): SnippetTabKey => {
    return clientType === "custom" ? "stdio" : "connect";
  };

  const handleCopySnippet = async (field: string, value: string) => {
    try {
      if (typeof navigator !== "undefined" && navigator.clipboard) {
        await navigator.clipboard.writeText(value);
      }
    } catch {
      // Clipboard API may be restricted in headless contexts
    }
    setCopiedField(field);
    setTimeout(() => {
      setCopiedField((cur) => (cur === field ? null : cur));
    }, 2000);
  };

  const buildLocalSnippets = (
    prov: DeviceAgentProvisioned
  ): Record<SnippetTabKey, string> => {
    const origin =
      typeof window !== "undefined"
        ? window.location.origin
        : "http://localhost:3001";
    const mcpEndpoint = `${origin}/api/mcp/rpc`;
    const headers = { Authorization: `Bearer ${prov.api_key}` };
    const servers = (entry: object) =>
      JSON.stringify({ mcpServers: { decisioncontext: entry } }, null, 2);
    const jsonSnippet = servers({ type: "http", url: mcpEndpoint, headers });
    return {
      connect: `# Finds the coding agents on your computer and connects them. Run it in your copy of the\n# DecisionContext folder and paste the key above when it asks.\npython3 mcp/decisioncontext_connect.py --key --url ${mcpEndpoint}`,
      antigravity: servers({ serverUrl: mcpEndpoint, headers }),
      copilot: servers({ type: "http", url: mcpEndpoint, headers, tools: ["*"] }),
      opencode: JSON.stringify(
        { mcp: { servers: { decisioncontext: { type: "remote", url: mcpEndpoint, oauth: false, headers } } } },
        null,
        2
      ),
      cline: servers({ type: "streamableHttp", url: mcpEndpoint, headers }),
      claude_cli: `claude mcp add --transport http decisioncontext ${mcpEndpoint} --header "Authorization: Bearer ${prov.api_key}"`,
      claude_json: jsonSnippet,
      codex: `[mcp_servers.decisioncontext]\nurl = "${mcpEndpoint}"\nbearer_token_env_var = "DECISIONCONTEXT_AGENT_TOKEN"\n# export DECISIONCONTEXT_AGENT_TOKEN="${prov.api_key}"`,
      cursor: jsonSnippet,
      gemini: servers({ httpUrl: mcpEndpoint, headers }),
      capture: `# Run in your repository. It asks for the key and the project.\n# For another agent, add: --client codex, gemini, cursor or antigravity\npython3 /path/to/decisioncontext/mcp/decisioncontext_capture.py setup --url ${origin}/api/mcp/rpc`,
      stdio: `DECISIONCONTEXT_URL=${mcpEndpoint} DECISIONCONTEXT_AGENT_TOKEN=${prov.api_key} python3 mcp/decisioncontext_mcp.py`,
    };
  };

  const handleCreateDeviceAgent = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!agentName.trim()) {
      setStatusError("Enter a name for your device agent.");
      return;
    }
    setSubmittingAgent(true);
    setStatusError(null);
    setStatusNotice(null);
    try {
      const created = await api.createDeviceAgent(actorOverride, {
        name: agentName.trim(),
        client_type: agentClientType,
        device_label: agentDeviceLabel.trim(),
        clearance_level: agentClearance,
        scopes: agentScopes,
        expires_in_days: 90,
      });
      setProvisionedAgent(created);
      setSnippetTab(defaultSnippetForClient(created.agent.client_type));
      setDeviceAgents((prev) => [created.agent, ...prev]);
      setAgentName("");
      setAgentDeviceLabel("");
      setStatusNotice(
        `Provisioned @${created.agent.handle}. Copy the token below now—it won't be shown again.`
      );
      await onChanged(`Connected local agent @${created.agent.handle}`);
    } catch (err) {
      setStatusError(
        err instanceof Error ? err.message : "Failed to provision device agent"
      );
    } finally {
      setSubmittingAgent(false);
    }
  };

  const handleRotateDeviceAgent = async (keyId: string) => {
    setBusyKeyId(keyId);
    setStatusError(null);
    setStatusNotice(null);
    try {
      const rotated = await api.rotateDeviceAgentKey(actorOverride, keyId);
      setProvisionedAgent(rotated);
      setSnippetTab(defaultSnippetForClient(rotated.agent.client_type));
      setDeviceAgents((prev) =>
        prev.map((item) => (item.id === keyId ? rotated.agent : item))
      );
      setStatusNotice(
        `Rotated key for @${rotated.agent.handle}. Update your local client config.`
      );
    } catch (err) {
      setStatusError(
        err instanceof Error ? err.message : "Failed to rotate key"
      );
    } finally {
      setBusyKeyId(null);
    }
  };

  const handleRevokeDeviceAgent = async (keyId: string) => {
    setBusyKeyId(keyId);
    setStatusError(null);
    setStatusNotice(null);
    try {
      const revoked = await api.revokeDeviceAgent(actorOverride, keyId);
      setDeviceAgents((prev) =>
        prev.map((item) => (item.id === keyId ? revoked : item))
      );
      if (provisionedAgent?.agent.id === keyId) {
        setProvisionedAgent(null);
      }
      setStatusNotice(`Revoked token for @${revoked.handle}.`);
      await onChanged(`Revoked device agent @${revoked.handle}`);
    } catch (err) {
      setStatusError(
        err instanceof Error ? err.message : "Failed to revoke agent key"
      );
    } finally {
      setBusyKeyId(null);
    }
  };

  /** A wrong key or a retired model otherwise shows only as agents quietly using offline logic. */
  const testAi = async () => {
    setStatusError(null);
    setStatusNotice(null);
    const res = await api.testAi(actorOverride);
    if (res.ok) setStatusNotice(res.message);
    else setStatusError(res.message);
    setSettings(await api.getSettings(actorOverride));
    await onChanged(res.message); // refreshes the AI status in the sidebar
  };

  const handleSaveAi = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!modelInput.trim()) return;
    setSaving(true);
    setStatusError(null);
    setStatusNotice(null);
    try {
      const updated = await api.patchSettings(actorOverride, {
        ai_provider: aiProvider,
        ai_model: modelInput.trim(),
        ...(aiProvider === "bedrock" ? { ai_region: regionInput } : {}),
        ...(aiProvider === "custom" ? { ai_base_url: baseUrlInput } : {}),
        ...(apiKeyInput.trim() ? { ai_api_key: apiKeyInput.trim() } : {}),
      });
      setSettings(updated);
      setApiKeyInput("");
      setBaseUrlInput(updated.ai.custom_base_url);
      if (updated.ai.live) await testAi();
      else await onChanged(`${AI_PROVIDERS[updated.ai.provider].label} saved. It still needs a key.`);
    } catch (err) {
      setStatusError(err instanceof Error ? err.message : "Failed to save AI settings");
    } finally {
      setSaving(false);
    }
  };

  const handleSaveEmail = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setStatusError(null);
    setStatusNotice(null);
    try {
      const updated = await api.patchSettings(actorOverride, {
        smtp_host: smtpHost.trim(),
        smtp_port: Number(smtpPort) || 587,
        smtp_user: smtpUser.trim(),
        smtp_from: smtpFrom.trim(),
        ...(smtpPassword ? { smtp_password: smtpPassword } : {}),
        imap_host: imapHost.trim(),
        imap_port: Number(imapPort) || 993,
        imap_user: imapUser.trim(),
        ...(imapPassword ? { imap_password: imapPassword } : {}),
      });
      setSettings(updated);
      setSmtpPassword("");
      setImapPassword("");
      setStatusNotice("Email settings saved.");
      await onChanged("Email settings saved");
    } catch (err) {
      setStatusError(err instanceof Error ? err.message : "Failed to save email settings");
    } finally {
      setSaving(false);
    }
  };

  const updatePerson = async (person: Participant, patch: ParticipantPatch) => {
    setStatusError(null);
    try {
      await api.updateParticipant(actorOverride, person.id, patch);
      await onChanged(
        patch.is_active === false
          ? `${person.name} was removed and signed out`
          : patch.is_active
          ? `${person.name} can sign in again`
          : `Access for ${person.name} updated`
      );
    } catch (err) {
      setStatusError(err instanceof Error ? err.message : "Could not update this person");
    }
  };

  const createResetLink = async (person: Participant) => {
    setStatusError(null);
    try {
      const res = await api.createResetLink(actorOverride, person.id);
      setResetLink({ name: person.name, url: `${window.location.origin}${res.reset_url_path}` });
    } catch (err) {
      setStatusError(err instanceof Error ? err.message : "Could not create a reset link");
    }
  };

  const handleChangePassword = async (e: React.FormEvent) => {
    e.preventDefault();
    setStatusError(null);
    setStatusNotice(null);
    setSaving(true);
    try {
      await api.changePassword({ current_password: currentPassword, new_password: newPassword });
      setCurrentPassword("");
      setNewPassword("");
      setStatusNotice("Password changed. You are signed out everywhere else.");
    } catch (err) {
      setStatusError(err instanceof Error ? err.message : "Could not change your password");
    } finally {
      setSaving(false);
    }
  };

  const handleCreateInvite = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!inviteEmail.trim()) return;
    setSaving(true);
    setStatusError(null);
    try {
      const created = await api.createInvite(actorOverride, {
        email: inviteEmail.trim(),
        role: inviteRole,
        clearance_level: inviteClearance,
        scopes:
          inviteClearance >= 4
            ? ["product", "engineering", "executive", "security"]
            : ["product", "engineering"],
      });
      const origin =
        typeof window !== "undefined" ? window.location.origin : "http://127.0.0.1:3001";
      setGeneratedInviteUrl(`${origin}/?invite=${created.token}`);
      setInviteEmail("");
      setStatusNotice(`Invite generated for ${created.email}`);
    } catch (err) {
      setStatusError(err instanceof Error ? err.message : "Failed to create invite");
    } finally {
      setSaving(false);
    }
  };

  const handleCreateParticipant = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!pName.trim() || !pHandle.trim()) return;
    setSaving(true);
    setStatusError(null);
    try {
      await api.createParticipant(actorOverride, {
        kind: pKind,
        name: pName.trim(),
        handle: pHandle.trim(),
        role: pKind === "agent" ? "worker_agent" : "member",
        title: pTitle.trim() || (pKind === "agent" ? "Worker Agent" : "Member"),
        clearance_level: pClearance,
        scopes:
          pClearance >= 4
            ? ["product", "engineering", "executive", "security"]
            : ["product", "engineering"],
      });
      const cleanHandle = pHandle.trim();
      setPName("");
      setPHandle("");
      setPTitle("");
      await onChanged(`Added @${cleanHandle} to workspace`);
    } catch (err) {
      setStatusError(err instanceof Error ? err.message : "Failed to add participant");
    } finally {
      setSaving(false);
    }
  };

  const handleRenameWorkspace = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!wsNameInput.trim()) return;
    setSaving(true);
    setStatusError(null);
    try {
      const updated = await api.patchSettings(actorOverride, {
        workspace_name: wsNameInput.trim(),
      });
      setSettings(updated);
      await onChanged(`Workspace renamed to "${updated.workspace_name}"`);
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Workspace Settings"
      subtitle="AI, email, your team, and the agents and tools connected to this workspace."
      maxWidth="max-w-2xl"
    >
      <div className="space-y-4">
        {/* Pill Tabs */}
        <div className="flex flex-wrap items-center gap-1 border-b border-zinc-200/70 dark:border-white/[0.07] pb-3">
          {(
            [
              ["ai", "AI", Cpu],
              ["email", "Email", Mail],
              ["team", "Team & Invites", Users],
              ["mcp", "MCP Tools", Wrench],
              ["devices", "Device Agents", Bot],
              ["workspace", "Workspace", RotateCcw],
              ["account", "My password", KeyRound],
            ] as [TabKey, string, React.ComponentType<{ className?: string }>][]
          ).map(([key, label, Icon]) => (
            <button
              key={key}
              onClick={() => {
                setTab(key);
                setStatusNotice(null);
                setStatusError(null);
              }}
              className={cn(
                "inline-flex items-center gap-1.5 rounded-full px-3 py-1.5 text-xs font-medium transition-colors",
                tab === key
                  ? "bg-zinc-900/[0.07] dark:bg-white/[0.09] text-zinc-950 dark:text-white"
                  : "text-zinc-500 hover:text-zinc-900 dark:hover:text-zinc-200"
              )}
            >
              <Icon className="h-3.5 w-3.5" />
              {label}
            </button>
          ))}
        </div>

        {statusNotice && (
          <div className="rounded-lg border border-emerald-500/25 bg-emerald-500/10 px-3.5 py-2 text-xs text-emerald-700 dark:text-emerald-300">
            {statusNotice}
          </div>
        )}
        {statusError && (
          <div className="rounded-lg border border-rose-500/25 bg-rose-500/10 px-3.5 py-2 text-xs text-rose-700 dark:text-rose-300">
            {statusError}
          </div>
        )}
        {!isAdmin && tab !== "devices" && (
          <div className="rounded-lg border border-amber-500/25 bg-amber-500/10 px-3.5 py-2 text-xs text-amber-700 dark:text-amber-300">
            You can look but not change anything here. Ask a workspace admin.
          </div>
        )}

        {/* AI Tab */}
        {tab === "ai" && settings && (
          <form onSubmit={handleSaveAi} className="space-y-4 text-xs">
            <div className="flex items-center justify-between rounded-xl border border-zinc-200/80 dark:border-white/[0.08] bg-zinc-50/40 dark:bg-white/[0.02] px-4 py-3">
              <div>
                <div className="font-medium text-zinc-950 dark:text-zinc-100">
                  In use: {AI_PROVIDERS[settings.ai.provider].label}
                </div>
                <div className="text-[11px] text-zinc-500 font-mono mt-0.5">
                  {settings.ai.address || "No server address yet"}
                </div>
              </div>
              <Badge
                tone={
                  settings.ai.error ? "rose" : settings.ai.live ? "emerald" : "amber"
                }
              >
                {settings.ai.error
                  ? "Not working"
                  : settings.ai.live
                  ? "Set up"
                  : "Not set up: agents use offline logic"}
              </Badge>
            </div>

            <div>
              <div className="font-medium text-zinc-700 dark:text-zinc-300 mb-1.5">AI provider</div>
              <div role="radiogroup" aria-label="AI provider" className="grid gap-1.5 sm:grid-cols-3">
                {(Object.keys(AI_PROVIDERS) as AIProviderName[]).map((p) => (
                  <button
                    key={p}
                    type="button"
                    role="radio"
                    aria-checked={aiProvider === p}
                    onClick={() => {
                      setAiProvider(p);
                      setModelInput(settings.ai.providers[p].model);
                      setApiKeyInput("");
                    }}
                    className={cn(
                      "h-9 rounded-lg border px-3 font-medium transition-colors",
                      aiProvider === p
                        ? "border-brand-500/50 bg-brand-500/12 text-brand-500 dark:text-brand-300"
                        : "border-zinc-200/80 dark:border-white/[0.08] bg-surface-0 text-zinc-600 dark:text-zinc-400 hover:text-zinc-900 dark:hover:text-zinc-200"
                    )}
                  >
                    {AI_PROVIDERS[p].label}
                  </button>
                ))}
              </div>
              <p className="mt-1.5 text-[11.5px] text-zinc-500">{AI_PROVIDERS[aiProvider].hint}</p>
            </div>

            {aiProvider === "bedrock" && (
              <label className="block font-medium text-zinc-700 dark:text-zinc-300">
                <span className="mb-1.5 block">AWS region</span>
                <input
                  required
                  value={regionInput}
                  onChange={(e) => setRegionInput(e.target.value)}
                  placeholder="us-east-1"
                  className="h-9 w-full rounded-lg border border-zinc-200/80 dark:border-white/[0.08] bg-surface-0 px-3 font-mono text-xs text-zinc-900 dark:text-zinc-100 focus:border-brand-500/60 focus:outline-hidden"
                />
              </label>
            )}
            {aiProvider === "custom" && (
              <label className="block font-medium text-zinc-700 dark:text-zinc-300">
                <span className="mb-1.5 block">Server address</span>
                <input
                  required
                  type="url"
                  value={baseUrlInput}
                  onChange={(e) => setBaseUrlInput(e.target.value)}
                  placeholder="https://api.openai.com/v1"
                  className="h-9 w-full rounded-lg border border-zinc-200/80 dark:border-white/[0.08] bg-surface-0 px-3 font-mono text-xs text-zinc-900 dark:text-zinc-100 focus:border-brand-500/60 focus:outline-hidden"
                />
                <span className="mt-1.5 block text-[11.5px] font-normal text-zinc-500">
                  Usually ends in /v1. If you change it, enter the key again.
                </span>
              </label>
            )}

            <div>
              <label className="flex items-center justify-between font-medium text-zinc-700 dark:text-zinc-300 mb-1.5">
                <span className="inline-flex items-center gap-1.5">
                  <KeyRound className="h-3.5 w-3.5 text-zinc-400" />
                  {AI_PROVIDERS[aiProvider].keyLabel}
                </span>
                {settings.ai.providers[aiProvider].key_saved && (
                  <span className="text-[11px] font-mono text-emerald-600 dark:text-emerald-400">
                    Saved in workspace
                  </span>
                )}
              </label>
              <input
                type="password"
                value={apiKeyInput}
                onChange={(e) => setApiKeyInput(e.target.value)}
                placeholder={
                  settings.ai.providers[aiProvider].key_saved
                    ? "Key saved (enter a new one to replace it)"
                    : AI_PROVIDERS[aiProvider].keyExample
                }
                className="h-9 w-full rounded-lg border border-zinc-200/80 dark:border-white/[0.08] bg-surface-0 px-3 font-mono text-xs text-zinc-900 dark:text-zinc-100 focus:border-brand-500/60 focus:outline-hidden"
              />
            </div>

            <div>
              <label className="block font-medium text-zinc-700 dark:text-zinc-300 mb-1.5">
                Model
              </label>
              <input
                value={modelInput}
                onChange={(e) => setModelInput(e.target.value)}
                placeholder={AI_PROVIDERS[aiProvider].modelExample}
                className="h-9 w-full rounded-lg border border-zinc-200/80 dark:border-white/[0.08] bg-surface-0 px-3 font-mono text-xs text-zinc-900 dark:text-zinc-100 focus:border-brand-500/60 focus:outline-hidden"
              />
              <div className="mt-2 flex flex-wrap gap-1.5">
                {AI_PROVIDERS[aiProvider].models.map((m) => (
                  <button
                    key={m}
                    type="button"
                    onClick={() => setModelInput(m)}
                    className={cn(
                      "rounded-full border px-2.5 py-1 font-mono text-[11px] transition-colors",
                      modelInput === m
                        ? "border-brand-500/50 bg-brand-500/12 text-brand-500 dark:text-brand-300"
                        : "border-zinc-200/80 dark:border-white/[0.08] bg-surface-0 text-zinc-500 hover:text-zinc-900 dark:hover:text-zinc-200"
                    )}
                  >
                    {m}
                  </button>
                ))}
              </div>
            </div>

            {settings.ai.error && !statusError && (
              <p className="text-[11.5px] text-rose-600 dark:text-rose-400">
                The last AI request failed, so agents used offline logic: {settings.ai.error}
              </p>
            )}

            <div className="flex justify-end gap-2">
              <Button
                type="button"
                variant="secondary"
                disabled={saving || !isAdmin || !settings.ai.live || aiProvider !== settings.ai.provider}
                onClick={async () => {
                  setSaving(true);
                  try {
                    await testAi();
                  } catch (err) {
                    setStatusError(err instanceof Error ? err.message : "Test failed");
                  } finally {
                    setSaving(false);
                  }
                }}
              >
                Test connection
              </Button>
              <Button type="submit" variant="primary" disabled={saving || !isAdmin}>
                <Check className="h-3.5 w-3.5" />
                {saving ? "Saving..." : "Save AI Settings"}
              </Button>
            </div>
          </form>
        )}

        {/* Email Bridge Tab */}
        {tab === "email" && (
          <form onSubmit={handleSaveEmail} className="space-y-4 text-xs">
            <div className="rounded-xl border border-zinc-200/80 dark:border-white/[0.08] bg-zinc-50/40 dark:bg-white/[0.02] p-4 space-y-2.5">
              <div className="flex items-center justify-between">
                <span className="font-semibold text-zinc-950 dark:text-zinc-100">
                  Outbound SMTP Server
                </span>
                <div className="flex items-center gap-2">
                  <Badge tone={settings?.smtp_configured ? "emerald" : "neutral"}>
                    {settings?.smtp_configured ? "Configured" : "Unconfigured"}
                  </Badge>
                  <Button
                    type="button"
                    size="xs"
                    variant="secondary"
                    disabled={saving}
                    onClick={async () => {
                      setStatusError(null);
                      setStatusNotice(null);
                      const res = await api.testSmtp(actorOverride);
                      if (res.ok) setStatusNotice(res.message);
                      else setStatusError(res.message);
                    }}
                  >
                    Test SMTP
                  </Button>
                </div>
              </div>
              <div className="grid grid-cols-3 gap-2">
                <input
                  value={smtpHost}
                  onChange={(e) => setSmtpHost(e.target.value)}
                  placeholder="smtp.example.com"
                  className="col-span-2 h-8 rounded-lg border border-zinc-200/80 dark:border-white/[0.08] bg-surface-1 px-2.5 text-zinc-900 dark:text-zinc-100 focus:outline-hidden"
                />
                <input
                  type="number"
                  value={smtpPort}
                  onChange={(e) => setSmtpPort(Number(e.target.value))}
                  placeholder="587"
                  className="h-8 rounded-lg border border-zinc-200/80 dark:border-white/[0.08] bg-surface-1 px-2.5 font-mono text-zinc-900 dark:text-zinc-100 focus:outline-hidden"
                />
                <input
                  value={smtpUser}
                  onChange={(e) => setSmtpUser(e.target.value)}
                  placeholder="SMTP username"
                  className="h-8 rounded-lg border border-zinc-200/80 dark:border-white/[0.08] bg-surface-1 px-2.5 text-zinc-900 dark:text-zinc-100 focus:outline-hidden"
                />
                <input
                  type="password"
                  value={smtpPassword}
                  onChange={(e) => setSmtpPassword(e.target.value)}
                  placeholder="Password (leave blank to keep)"
                  className="h-8 rounded-lg border border-zinc-200/80 dark:border-white/[0.08] bg-surface-1 px-2.5 text-zinc-900 dark:text-zinc-100 focus:outline-hidden"
                />
                <input
                  value={smtpFrom}
                  onChange={(e) => setSmtpFrom(e.target.value)}
                  placeholder="From email"
                  className="h-8 rounded-lg border border-zinc-200/80 dark:border-white/[0.08] bg-surface-1 px-2.5 text-zinc-900 dark:text-zinc-100 focus:outline-hidden"
                />
              </div>
            </div>

            <div className="rounded-xl border border-zinc-200/80 dark:border-white/[0.08] bg-zinc-50/40 dark:bg-white/[0.02] p-4 space-y-2.5">
              <div className="flex items-center justify-between">
                <span className="font-semibold text-zinc-950 dark:text-zinc-100">
                  Inbound IMAP Mailbox
                </span>
                <div className="flex items-center gap-2">
                  <Badge tone={settings?.imap_configured ? "emerald" : "neutral"}>
                    {settings?.imap_configured ? "Configured" : "Unconfigured"}
                  </Badge>
                  <Button
                    type="button"
                    size="xs"
                    variant="secondary"
                    disabled={saving}
                    onClick={async () => {
                      setStatusError(null);
                      setStatusNotice(null);
                      try {
                        const res = await api.syncImap(actorOverride);
                        setStatusNotice(`Got ${count(res.synced_count, "email")}.`);
                        await onChanged("Synced IMAP inbox");
                      } catch (err) {
                        setStatusError(
                          err instanceof Error ? err.message : "IMAP sync failed"
                        );
                      }
                    }}
                  >
                    <RefreshCw className="h-3 w-3" /> Sync IMAP
                  </Button>
                </div>
              </div>
              <div className="grid grid-cols-3 gap-2">
                <input
                  value={imapHost}
                  onChange={(e) => setImapHost(e.target.value)}
                  placeholder="imap.example.com"
                  className="col-span-2 h-8 rounded-lg border border-zinc-200/80 dark:border-white/[0.08] bg-surface-1 px-2.5 text-zinc-900 dark:text-zinc-100 focus:outline-hidden"
                />
                <input
                  type="number"
                  value={imapPort}
                  onChange={(e) => setImapPort(Number(e.target.value))}
                  placeholder="993"
                  className="h-8 rounded-lg border border-zinc-200/80 dark:border-white/[0.08] bg-surface-1 px-2.5 font-mono text-zinc-900 dark:text-zinc-100 focus:outline-hidden"
                />
                <input
                  value={imapUser}
                  onChange={(e) => setImapUser(e.target.value)}
                  placeholder="IMAP username"
                  className="col-span-2 h-8 rounded-lg border border-zinc-200/80 dark:border-white/[0.08] bg-surface-1 px-2.5 text-zinc-900 dark:text-zinc-100 focus:outline-hidden"
                />
                <input
                  type="password"
                  value={imapPassword}
                  onChange={(e) => setImapPassword(e.target.value)}
                  placeholder="Password (leave blank to keep)"
                  className="h-8 rounded-lg border border-zinc-200/80 dark:border-white/[0.08] bg-surface-1 px-2.5 text-zinc-900 dark:text-zinc-100 focus:outline-hidden"
                />
              </div>
            </div>

            <div className="flex justify-end">
              <Button type="submit" variant="primary" disabled={saving || !isAdmin}>
                <Check className="h-3.5 w-3.5" />
                {saving ? "Saving..." : "Save email settings"}
              </Button>
            </div>
          </form>
        )}

        {/* Team & Invites Tab */}
        {tab === "team" && (
          <div className="space-y-4 text-xs">
            <SearchField
              value={teamSearch.query}
              onChange={teamSearch.setQuery}
              placeholder={`Find among ${participants.length} people and agents`}
            />
            <div className="max-h-40 overflow-y-auto divide-y divide-zinc-200/70 dark:divide-white/[0.06] rounded-xl border border-zinc-200/80 dark:border-white/[0.08] bg-zinc-50/40 dark:bg-white/[0.02]">
              {teamSearch.visible.map((p) => (
                <div
                  key={p.id}
                  className="flex items-center justify-between gap-3 px-3.5 py-2.5"
                >
                  <div className="flex items-center gap-2.5 min-w-0">
                    <ParticipantAvatar participant={p} size="sm" />
                    <div className="min-w-0">
                      <div className="flex items-center gap-1.5">
                        <span className="font-medium text-zinc-950 dark:text-zinc-100 truncate">
                          {p.name}
                        </span>
                        <span className="font-mono text-[10.5px] text-zinc-400">
                          @{p.handle}
                        </span>
                      </div>
                      <div className="text-[11px] text-zinc-500 truncate">
                        {p.title}
                        {p.email ? ` · ${p.email}` : ""}
                      </div>
                    </div>
                  </div>
                  <div className="flex items-center gap-1.5 shrink-0">
                    {!p.is_active && <Badge tone="neutral">Removed</Badge>}
                    {p.kind === "human" && isAdmin && p.id !== currentActor.id && (
                      <PersonActions
                        person={p}
                        actor={currentActor}
                        onUpdate={(patch) => updatePerson(p, patch)}
                        onResetLink={() => createResetLink(p)}
                      />
                    )}
                    <Badge tone={p.kind === "agent" ? "purple" : "neutral"}>
                      {p.kind === "agent" && <Bot className="h-3 w-3" />}
                      {p.role}
                    </Badge>
                    <Badge tone="neutral" className="font-mono">
                      L{p.clearance_level}
                    </Badge>
                  </div>
                </div>
              ))}
              <PeopleSearchNote shown={teamSearch.visible.length} hiddenCount={teamSearch.hiddenCount} />
            </div>

            {resetLink && (
              <div className="rounded-xl border border-brand-500/25 bg-brand-500/[0.07] px-3.5 py-2.5 space-y-1.5">
                <p>
                  Send this link to {resetLink.name} privately. It works once, within 24 hours, and
                  lets whoever opens it into the account.
                </p>
                <div className="flex items-center gap-2">
                  <input
                    readOnly
                    aria-label="Password reset link"
                    value={resetLink.url}
                    onFocus={(e) => e.target.select()}
                    className="h-8 min-w-0 flex-1 rounded-lg border border-zinc-200/80 dark:border-white/[0.08] bg-surface-1 px-2.5 font-mono text-[11px]"
                  />
                  <Button
                    type="button"
                    size="xs"
                    variant="secondary"
                    onClick={() => handleCopySnippet("reset", resetLink.url)}
                  >
                    {copiedField === "reset" ? "Copied" : "Copy"}
                  </Button>
                </div>
              </div>
            )}

            <form
              onSubmit={handleCreateInvite}
              className="rounded-xl border border-zinc-200/80 dark:border-white/[0.08] bg-zinc-50/40 dark:bg-white/[0.02] p-4 space-y-2.5"
            >
              <div className="flex items-center gap-1.5 font-semibold text-zinc-900 dark:text-zinc-200">
                <Link2 className="h-3.5 w-3.5 text-brand-400" />
                Invite Teammate via Link
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-4 gap-2">
                <input
                  type="email"
                  required
                  value={inviteEmail}
                  onChange={(e) => setInviteEmail(e.target.value)}
                  placeholder="teammate@company.com"
                  className="sm:col-span-2 h-8 rounded-lg border border-zinc-200/80 dark:border-white/[0.08] bg-surface-1 px-2.5 text-zinc-900 dark:text-zinc-100 focus:outline-hidden"
                />
                <select
                  value={inviteRole}
                  onChange={(e) => setInviteRole(e.target.value)}
                  className="h-8 rounded-lg border border-zinc-200/80 dark:border-white/[0.08] bg-surface-1 px-2.5 text-zinc-900 dark:text-zinc-100 focus:outline-hidden"
                >
                  <option value="member">Member</option>
                  <option value="owner">Admin / Owner</option>
                  <option value="contractor">Contractor</option>
                </select>
                <select
                  value={inviteClearance}
                  onChange={(e) => setInviteClearance(Number(e.target.value))}
                  className="h-8 rounded-lg border border-zinc-200/80 dark:border-white/[0.08] bg-surface-1 px-2.5 text-zinc-900 dark:text-zinc-100 focus:outline-hidden"
                >
                  <option value={1}>L1 Restricted</option>
                  <option value={2}>L2 Internal</option>
                  <option value={3}>L3 Core Eng</option>
                  <option value={4}>L4 Executive</option>
                </select>
              </div>
              <div className="flex items-center justify-between gap-2">
                {generatedInviteUrl ? (
                  <div className="flex flex-1 items-center gap-2 rounded-lg border border-zinc-200/80 dark:border-white/[0.08] bg-surface-1 px-2.5 py-1.5 font-mono text-[11px] min-w-0">
                    <span className="truncate flex-1 text-zinc-700 dark:text-zinc-300">
                      {generatedInviteUrl}
                    </span>
                    <button
                      type="button"
                      onClick={() => {
                        navigator.clipboard?.writeText(generatedInviteUrl).catch(() => {});
                        setCopiedInvite(true);
                        setTimeout(() => setCopiedInvite(false), 1800);
                      }}
                      className="text-zinc-400 hover:text-brand-400 shrink-0"
                    >
                      {copiedInvite ? (
                        <Check className="h-3.5 w-3.5 text-emerald-500" />
                      ) : (
                        <Copy className="h-3.5 w-3.5" />
                      )}
                    </button>
                  </div>
                ) : (
                  <span className="text-[11px] text-zinc-500">
                    Generate a single-use onboarding link for a colleague.
                  </span>
                )}
                <Button type="submit" size="xs" variant="primary" disabled={saving || !isAdmin}>
                  Generate Invite
                </Button>
              </div>
            </form>

            <form
              onSubmit={handleCreateParticipant}
              className="rounded-xl border border-zinc-200/80 dark:border-white/[0.08] bg-zinc-50/40 dark:bg-white/[0.02] p-4 space-y-2.5"
            >
              <div className="font-semibold text-zinc-900 dark:text-zinc-200">
                Add Worker Agent or Roster Entry
              </div>
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
                <select
                  value={pKind}
                  onChange={(e) => setPKind(e.target.value as "human" | "agent")}
                  className="h-8 rounded-lg border border-zinc-200/80 dark:border-white/[0.08] bg-surface-1 px-2.5 text-zinc-900 dark:text-zinc-100 focus:outline-hidden"
                >
                  <option value="agent">Worker Agent</option>
                  <option value="human">Human</option>
                </select>
                <input
                  required
                  value={pName}
                  onChange={(e) => setPName(e.target.value)}
                  placeholder="Name"
                  className="h-8 rounded-lg border border-zinc-200/80 dark:border-white/[0.08] bg-surface-1 px-2.5 text-zinc-900 dark:text-zinc-100 focus:outline-hidden"
                />
                <input
                  required
                  value={pHandle}
                  onChange={(e) => setPHandle(e.target.value)}
                  placeholder="handle"
                  className="h-8 rounded-lg border border-zinc-200/80 dark:border-white/[0.08] bg-surface-1 px-2.5 font-mono text-zinc-900 dark:text-zinc-100 focus:outline-hidden"
                />
                <select
                  value={pClearance}
                  onChange={(e) => setPClearance(Number(e.target.value))}
                  className="h-8 rounded-lg border border-zinc-200/80 dark:border-white/[0.08] bg-surface-1 px-2.5 text-zinc-900 dark:text-zinc-100 focus:outline-hidden"
                >
                  <option value={1}>L1 Restricted</option>
                  <option value={2}>L2 Internal</option>
                  <option value={3}>L3 Core Eng</option>
                  <option value={4}>L4 Executive</option>
                </select>
              </div>
              <div className="flex items-center gap-2">
                <input
                  value={pTitle}
                  onChange={(e) => setPTitle(e.target.value)}
                  placeholder="Title / specialization (e.g. Security Review Agent)"
                  className="flex-1 h-8 rounded-lg border border-zinc-200/80 dark:border-white/[0.08] bg-surface-1 px-2.5 text-zinc-900 dark:text-zinc-100 focus:outline-hidden"
                />
                <Button type="submit" size="xs" variant="secondary" disabled={saving || !isAdmin}>
                  <Plus className="h-3.5 w-3.5" /> Add
                </Button>
              </div>
            </form>
          </div>
        )}

        {/* MCP Tools Tab */}
        {tab === "mcp" && (
          <div className="space-y-2 text-xs">
            {mcpTools.map((tool) => (
              <div
                key={tool.id}
                className="flex items-start justify-between gap-3 rounded-xl border border-zinc-200/80 dark:border-white/[0.08] bg-zinc-50/40 dark:bg-white/[0.02] p-3.5"
              >
                <div>
                  <div className="flex items-center gap-2">
                    <span className="font-mono font-semibold text-zinc-950 dark:text-zinc-100">
                      {tool.name}
                    </span>
                    <Badge tone="neutral">{tool.server}</Badge>
                  </div>
                  <p className="mt-1 text-zinc-500">{tool.description}</p>
                </div>
                <Badge tone={tool.status === "connected" ? "emerald" : "neutral"}>
                  {tool.status}
                </Badge>
              </div>
            ))}
          </div>
        )}

        {/* Local Device Agents Tab */}
        {tab === "devices" && (
          <div className="space-y-4 text-xs">
            <div className="rounded-xl border border-emerald-500/20 bg-emerald-500/[0.06] px-3.5 py-2.5 text-emerald-800 dark:text-emerald-200">
              <div className="flex items-center gap-1.5 font-semibold">
                <KeyRound className="h-3.5 w-3.5" />
                Your coding agents
              </div>
              <p className="mt-1 text-[11px] leading-relaxed text-emerald-700/90 dark:text-emerald-300/90">
                Connect Claude Code, Codex, Antigravity, Cursor, Gemini CLI, Copilot, OpenCode or Cline on your computer.
                Keys are capped at your clearance (L{currentActor.clearance_level}) and cannot approve human gates,
                invite users, edit node ACLs, or delete WorkNodes.
              </p>
            </div>

            <form
              onSubmit={handleCreateDeviceAgent}
              className="space-y-3 rounded-xl border border-zinc-200/80 dark:border-white/[0.08] bg-zinc-50/50 dark:bg-white/[0.02] p-3.5"
            >
              <div className="font-semibold text-zinc-900 dark:text-zinc-100">
                Connect New Device Agent
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                <div>
                  <label className="mb-1 block text-[11px] font-medium text-zinc-500">
                    Agent Name
                  </label>
                  <input
                    type="text"
                    value={agentName}
                    onChange={(e) => setAgentName(e.target.value)}
                    placeholder="e.g. MacBook Claude Code"
                    className="w-full rounded-lg border border-zinc-200 dark:border-white/[0.1] bg-white dark:bg-zinc-900 px-3 py-1.5 text-xs text-zinc-900 dark:text-zinc-100 outline-hidden focus:border-zinc-400"
                  />
                </div>
                <div>
                  <label className="mb-1 block text-[11px] font-medium text-zinc-500">
                    Client Harness
                  </label>
                  <select
                    value={agentClientType}
                    onChange={(e) =>
                      setAgentClientType(e.target.value as DeviceAgentClientType)
                    }
                    className="w-full rounded-lg border border-zinc-200 dark:border-white/[0.1] bg-white dark:bg-zinc-900 px-3 py-1.5 text-xs text-zinc-900 dark:text-zinc-100 outline-hidden focus:border-zinc-400"
                  >
                    {DEVICE_CLIENT_OPTIONS.map((opt) => (
                      <option key={opt.id} value={opt.id}>
                        {opt.label} — {opt.hint}
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <label className="mb-1 block text-[11px] font-medium text-zinc-500">
                    Device / Host Label
                  </label>
                  <input
                    type="text"
                    value={agentDeviceLabel}
                    onChange={(e) => setAgentDeviceLabel(e.target.value)}
                    placeholder="e.g. dev-laptop / Linux Workstation"
                    className="w-full rounded-lg border border-zinc-200 dark:border-white/[0.1] bg-white dark:bg-zinc-900 px-3 py-1.5 text-xs text-zinc-900 dark:text-zinc-100 outline-hidden focus:border-zinc-400"
                  />
                </div>
                <div>
                  <label className="mb-1 block text-[11px] font-medium text-zinc-500">
                    Clearance Cap (max L{currentActor.clearance_level})
                  </label>
                  <select
                    value={agentClearance}
                    onChange={(e) => setAgentClearance(Number(e.target.value))}
                    className="w-full rounded-lg border border-zinc-200 dark:border-white/[0.1] bg-white dark:bg-zinc-900 px-3 py-1.5 text-xs text-zinc-900 dark:text-zinc-100 outline-hidden focus:border-zinc-400"
                  >
                    {[1, 2, 3, 4]
                      .filter((lvl) => lvl <= Math.max(1, currentActor.clearance_level || 1))
                      .map((lvl) => (
                        <option key={lvl} value={lvl}>
                          L{lvl} {lvl === 1 ? "(Public / Restricted)" : lvl === 2 ? "(Standard Engineering)" : lvl === 3 ? "(Sensitive / Internal)" : "(Executive Full Access)"}
                        </option>
                      ))}
                  </select>
                </div>
              </div>

              <div>
                <div className="mb-1.5 text-[11px] font-medium text-zinc-500">
                  MCP Scopes & Domain Permissions
                </div>
                <div className="flex flex-wrap gap-2">
                  {AGENT_SCOPE_OPTIONS.map((s) => {
                    const checked = agentScopes.includes(s.id);
                    return (
                      <label
                        key={s.id}
                        className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg border border-zinc-200 dark:border-white/[0.1] bg-white dark:bg-zinc-900 px-2.5 py-1 text-[11px]"
                        title={s.desc}
                      >
                        <input
                          type="checkbox"
                          checked={checked}
                          disabled={s.id === "read"}
                          onChange={() => toggleAgentScope(s.id)}
                          className="accent-zinc-900 dark:accent-zinc-100"
                        />
                        <span className="font-mono font-medium">{s.id}</span>
                      </label>
                    );
                  })}
                  {(currentActor.scopes || [])
                    .filter((s) => !["read", "write", "propose", "mcp"].includes(s))
                    .map((domainScope) => {
                      const checked = agentScopes.includes(domainScope);
                      return (
                        <label
                          key={domainScope}
                          className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg border border-zinc-200 dark:border-white/[0.1] bg-white dark:bg-zinc-900 px-2.5 py-1 text-[11px]"
                        >
                          <input
                            type="checkbox"
                            checked={checked}
                            onChange={() => toggleAgentScope(domainScope)}
                            className="accent-zinc-900 dark:accent-zinc-100"
                          />
                          <span className="font-mono">{domainScope}</span>
                        </label>
                      );
                    })}
                </div>
              </div>

              <div className="flex justify-end">
                <Button type="submit" disabled={submittingAgent}>
                  <Plus className="mr-1.5 h-3.5 w-3.5" />
                  {submittingAgent ? "Generating Token..." : "Generate Agent Token"}
                </Button>
              </div>
            </form>

            {provisionedAgent && (() => {
              const snippets = buildLocalSnippets(provisionedAgent);
              const snippetLabels: [SnippetTabKey, string][] = [
                ["connect", "All at once"],
                ["claude_cli", "Claude Code CLI"],
                ["claude_json", "Claude .mcp.json"],
                ["codex", "Codex TOML"],
                ["antigravity", "Antigravity"],
                ["cursor", "Cursor"],
                ["gemini", "Gemini CLI"],
                ["copilot", "Copilot"],
                ["opencode", "OpenCode"],
                ["cline", "Cline"],
                ["stdio", "Stdio Bridge"],
                ["capture", "Keep decisions"],
              ];
              return (
                <div className="space-y-3 rounded-xl border border-amber-500/35 bg-amber-500/[0.06] p-3.5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="font-semibold text-amber-900 dark:text-amber-200">
                      One-Time Token Ready for @{provisionedAgent.agent.handle}
                    </div>
                    <Badge tone="amber">Copy now — secret shown once</Badge>
                  </div>

                  <div className="flex items-center gap-2">
                    <code className="flex-1 overflow-x-auto rounded-lg border border-amber-500/25 bg-white dark:bg-zinc-950 px-3 py-1.5 font-mono text-[11px] text-zinc-900 dark:text-zinc-100">
                      {provisionedAgent.api_key}
                    </code>
                    <Button
                      type="button"
                      variant="secondary"
                      onClick={() =>
                        handleCopySnippet("api_key", provisionedAgent.api_key)
                      }
                    >
                      {copiedField === "api_key" ? (
                        <>
                          <Check className="mr-1 h-3.5 w-3.5 text-emerald-500" />
                          Copied
                        </>
                      ) : (
                        <>
                          <Copy className="mr-1 h-3.5 w-3.5" />
                          Copy Key
                        </>
                      )}
                    </Button>
                  </div>

                  <div className="flex flex-wrap gap-1.5">
                    {snippetLabels.map(([k, lbl]) => (
                      <button
                        key={k}
                        type="button"
                        onClick={() => setSnippetTab(k)}
                        className={`rounded-full px-2.5 py-1 text-[11px] font-medium transition-colors ${
                          snippetTab === k
                            ? "bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900"
                            : "bg-white/80 text-zinc-600 hover:bg-white dark:bg-zinc-900 dark:text-zinc-400"
                        }`}
                      >
                        {lbl}
                      </button>
                    ))}
                  </div>

                  <div className="overflow-hidden rounded-lg border border-zinc-200 dark:border-white/[0.1] bg-zinc-950">
                    <div className="flex items-center justify-between border-b border-white/[0.08] bg-zinc-900/90 px-3 py-1.5">
                      <span className="text-[11.5px] text-zinc-400">
                        {snippetLabels.find(([k]) => k === snippetTab)?.[1] ?? "Config"}
                      </span>
                      <button
                        type="button"
                        onClick={() =>
                          handleCopySnippet(`snippet_${snippetTab}`, snippets[snippetTab])
                        }
                        className="inline-flex items-center gap-1 rounded-lg bg-zinc-800 px-2 py-1 text-[10px] font-medium text-zinc-200 hover:bg-zinc-700"
                      >
                        {copiedField === `snippet_${snippetTab}` ? (
                          <>
                            <Check className="h-3 w-3 text-emerald-400" />
                            Copied
                          </>
                        ) : (
                          <>
                            <Copy className="h-3 w-3" />
                            Copy Config
                          </>
                        )}
                      </button>
                    </div>
                    <pre className="overflow-x-auto p-3 font-mono text-[11px] leading-relaxed text-zinc-100">
                      {snippets[snippetTab]}
                    </pre>
                  </div>
                </div>
              );
            })()}

            <div className="space-y-2">
              <div className="flex items-center justify-between">
                <span className="font-semibold text-zinc-900 dark:text-zinc-100">
                  Registered Device Agents ({deviceAgents.length})
                </span>
                <span className="text-[11px] text-zinc-500">
                  MCP endpoint: <code className="font-mono">/api/mcp/rpc</code> &amp; <code className="font-mono">/mcp</code>
                </span>
              </div>
              {deviceAgents.length === 0 ? (
                <div className="rounded-xl border border-dashed border-zinc-200 dark:border-white/[0.1] p-4 text-center text-zinc-500">
                  No local device agents registered yet. Generate a token above to connect your first one.
                </div>
              ) : (
                deviceAgents.map((agent) => {
                  const isRevoked = Boolean(agent.revoked_at) || !agent.is_active;
                  return (
                    <div
                      key={agent.id}
                      className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 rounded-xl border border-zinc-200/80 dark:border-white/[0.08] bg-zinc-50/40 dark:bg-white/[0.02] p-3"
                    >
                      <div className="min-w-0 space-y-1">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="font-semibold text-zinc-950 dark:text-zinc-100">
                            {agent.name}
                          </span>
                          <span className="font-mono text-[11px] text-zinc-500">
                            @{agent.handle}
                          </span>
                          <Badge tone={isRevoked ? "rose" : "emerald"}>
                            {isRevoked ? "revoked" : "active"}
                          </Badge>
                          <Badge tone="neutral">{agent.client_type}</Badge>
                          <Badge tone="neutral">L{agent.clearance_level}</Badge>
                        </div>
                        <div className="flex flex-wrap items-center gap-2 text-[11px] text-zinc-500">
                          <span className="font-mono">{agent.key_prefix}…</span>
                          {agent.device_label && <span>• {agent.device_label}</span>}
                          <span>• scopes: {agent.scopes.join(", ")}</span>
                          <span>
                            • {agent.last_used_at ? `last used ${new Date(agent.last_used_at).toLocaleString()}` : "never used"}
                          </span>
                        </div>
                      </div>
                      <div className="flex items-center gap-1.5 shrink-0">
                        {!isRevoked && (
                          <>
                            <Button
                              type="button"
                              variant="secondary"
                              disabled={busyKeyId === agent.id}
                              onClick={() => handleRotateDeviceAgent(agent.id)}
                            >
                              <RefreshCw className="mr-1 h-3 w-3" />
                              Rotate
                            </Button>
                            <Button
                              type="button"
                              variant="danger"
                              disabled={busyKeyId === agent.id}
                              onClick={() => handleRevokeDeviceAgent(agent.id)}
                            >
                              <Trash2 className="mr-1 h-3 w-3" />
                              Revoke
                            </Button>
                          </>
                        )}
                      </div>
                    </div>
                  );
                })
              )}
            </div>
          </div>
        )}

        {/* Account Tab */}
        {tab === "account" && (
          <form onSubmit={handleChangePassword} className="max-w-sm space-y-3 text-xs">
            {(
              [
                ["Current password", currentPassword, setCurrentPassword, "current-password"],
                ["New password", newPassword, setNewPassword, "new-password"],
              ] as const
            ).map(([label, value, setValue, autoComplete]) => (
              <label key={label} className="block font-medium text-zinc-700 dark:text-zinc-300">
                {label}
                <input
                  required
                  type="password"
                  autoComplete={autoComplete}
                  value={value}
                  onChange={(e) => setValue(e.target.value)}
                  className="mt-1.5 h-9 w-full rounded-lg border border-zinc-200/80 dark:border-white/[0.08] bg-surface-0 px-3 font-normal text-zinc-900 dark:text-zinc-100 focus:outline-hidden"
                />
              </label>
            ))}
            <Button type="submit" variant="primary" disabled={saving}>
              Change password
            </Button>
          </form>
        )}

        {/* Workspace Tab */}
        {tab === "workspace" && (
          <div className="space-y-4 text-xs">
            <form onSubmit={handleRenameWorkspace} className="flex items-end gap-2">
              <div className="flex-1">
                <label className="block font-medium text-zinc-700 dark:text-zinc-300 mb-1.5">
                  Workspace Name
                </label>
                <input
                  value={wsNameInput}
                  onChange={(e) => setWsNameInput(e.target.value)}
                  className="h-9 w-full rounded-lg border border-zinc-200/80 dark:border-white/[0.08] bg-surface-0 px-3 text-zinc-900 dark:text-zinc-100 focus:outline-hidden"
                />
              </div>
              <Button type="submit" variant="secondary" disabled={saving || !isAdmin}>
                Rename
              </Button>
            </form>

            <div className="rounded-xl border border-zinc-200/80 dark:border-white/[0.08] bg-zinc-50/40 dark:bg-white/[0.02] p-4 flex flex-wrap items-center justify-between gap-3">
              <div>
                <div className="font-medium text-zinc-950 dark:text-zinc-100">
                  Workspace State Management
                </div>
                <p className="mt-0.5 text-zinc-500">
                  Delete all projects in this workspace or restore initial sample content if running the sample workspace.
                </p>
              </div>
              <div className="flex items-center gap-2">
                <Button
                  type="button"
                  variant="danger"
                  disabled={saving || !isAdmin}
                  onClick={async () => {
                    const wsName = settings?.workspace_name ?? "";
                    const typed = window.prompt(
                      `This permanently deletes every work node with its spec, history, tasks and files, for everyone. It cannot be undone.\n\nType the workspace name (${wsName}) to continue:`
                    );
                    if (typed === null) return;
                    if (!wsName || typed.trim() !== wsName.trim()) {
                      setStatusError("Nothing was deleted: the name did not match.");
                      return;
                    }
                    setSaving(true);
                    try {
                      await api.clearWorkspace(actorOverride);
                      await onChanged("Cleared workspace to blank state");
                    } finally {
                      setSaving(false);
                    }
                  }}
                >
                  <Trash2 className="h-3.5 w-3.5" /> Delete all work nodes
                </Button>
                {settings?.workspace_id === "ws-vektor" && (
                  <Button
                    type="button"
                    variant="secondary"
                    disabled={saving || !isAdmin}
                    onClick={async () => {
                      setSaving(true);
                      try {
                        await api.resetWorkspace(actorOverride);
                        await onChanged("Restored initial Vektor Labs workspace");
                      } finally {
                        setSaving(false);
                      }
                    }}
                  >
                    <RotateCcw className="h-3.5 w-3.5" /> Restore Seed
                  </Button>
                )}
              </div>
            </div>
          </div>
        )}
      </div>
    </Modal>
  );
}
