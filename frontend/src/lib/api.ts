import type {
  AccessPolicy,
  AIProviderName,
  Attachment,
  AuthSession,
  ExecutionTask,
  ExternalBridgeMessage,
  FocusFeedResponse,
  DecisionSearchHit,
  GuardrailQueryResponse,
  InviteCreated,
  InviteLookup,
  ParticipantPatch,
  LiveRoomSession,
  LiveRoomSummaryOut,
  NodeCatchUp,
  CatchUpSummary,
  MCPToolDescriptor,
  NodeEdge,
  NodeType,
  Participant,
  Priority,
  StateMutationLog,
  StreamEvent,
  StreamPostResponse,
  MediaToken,
  WorkNode,
  WorkNodeDetail,
  WorkNodeLive,
  WorkNodeSummary,
  Workspace,
  WorkspaceBootstrap,
  WorkspaceSettings,
  DeviceAgentCreateInput,
  DeviceAgentKey,
  DeviceAgentProvisioned,
  ChatChannel,
  ChatMessage,
  ChatMessagePromoteInput,
  ChatMessagePromoteResult,
  MeetingAvailability,
  MeetingCreateInput,
  ScheduledMeeting,
} from "./types";

/** "unavailable" means we could not find out, so nobody should be signed out over it. */
type RefreshResult = "ok" | "denied" | "unavailable";
let refreshInFlight: Promise<RefreshResult> | null = null;

async function attemptTokenRefresh(): Promise<RefreshResult> {
  if (refreshInFlight) return refreshInFlight;
  const send = () =>
    fetch("/api/auth/refresh", {
      method: "POST",
      credentials: "include",
      headers: {
        "Content-Type": "application/json",
        "X-Requested-With": "DecisionContext",
      },
      cache: "no-store",
    });
  refreshInFlight = (async () => {
    try {
      // Each token works once, and using one twice signs the person out everywhere. Tabs share
      // the cookie, so they take turns. (Locks exist only on HTTPS and localhost.)
      const res = await (navigator.locks
        ? navigator.locks.request("decisioncontext-refresh", send)
        : send());
      if (res.ok) return "ok";
      return res.status === 401 || res.status === 403 ? "denied" : "unavailable";
    } catch {
      return "unavailable";
    } finally {
      refreshInFlight = null;
    }
  })();
  return refreshInFlight;
}

const SKIP_REFRESH_PREFIXES = [
  "/api/auth/login",
  "/api/auth/register",
  "/api/auth/accept-invite",
  "/api/auth/forgot-password",
  "/api/auth/reset-password",
  "/api/auth/refresh",
  "/api/auth/sample-session",
  "/api/auth/config",
];

async function request<T>(
  path: string,
  actorOverride: string | null,
  options: RequestInit = {},
  retryOn401 = true
): Promise<T> {
  const headers = new Headers(options.headers || {});
  headers.set("X-Requested-With", "DecisionContext");
  if (actorOverride) {
    headers.set("X-Actor-Id", actorOverride);
  }
  if (
    options.body &&
    !(options.body instanceof FormData) &&
    !headers.has("Content-Type")
  ) {
    headers.set("Content-Type", "application/json");
  }

  const res = await fetch(path, {
    ...options,
    headers,
    credentials: "include",
    cache: "no-store",
  });

  if (
    res.status === 401 &&
    retryOn401 &&
    !SKIP_REFRESH_PREFIXES.some((p) => path.startsWith(p))
  ) {
    const refreshed = await attemptTokenRefresh();
    if (refreshed === "ok") {
      return request<T>(path, actorOverride, options, false);
    }
    if (refreshed === "unavailable") {
      throw Object.assign(new Error("The server is not responding. Try again in a moment."), {
        status: 503,
      });
    }
  }

  if (!res.ok) {
    let detail = `Request failed (${res.status})`;
    try {
      const errBody = await res.json();
      if (Array.isArray(errBody?.detail)) {
        // Validation errors: one entry per field.
        detail = errBody.detail
          .map((d: { loc?: string[]; msg?: string }) => `${d.loc?.at(-1) ?? "Input"}: ${d.msg}`)
          .join(". ");
      } else if (errBody?.detail) {
        detail = String(errBody.detail);
      }
    } catch {
      // ignore parse error
    }
    const err = new Error(detail) as Error & { status?: number };
    err.status = res.status;
    throw err;
  }

  if (res.status === 204) return undefined as T;
  return res.json() as Promise<T>;
}

export const api = {
  // Authentication & Invites
  authConfig: () =>
    request<{ sample_workspace_enabled: boolean; min_password_length: number; registration_enabled: boolean }>(
      "/api/auth/config",
      null
    ),

  authRegister: (payload: {
    workspace_name: string;
    name: string;
    email: string;
    password: string;
    template: "blank" | "product_launch" | "engineering_rfc" | "incident_response";
  }) =>
    request<AuthSession>("/api/auth/register", null, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  authLogin: (payload: { email: string; password: string }) =>
    request<AuthSession>("/api/auth/login", null, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  authSampleSession: () =>
    request<AuthSession>("/api/auth/sample-session", null, {
      method: "POST",
    }),

  authRefresh: () =>
    request<AuthSession>("/api/auth/refresh", null, {
      method: "POST",
    }),

  authLogout: () =>
    request<{ status: string }>("/api/auth/logout", null, {
      method: "POST",
    }),

  authLogoutAll: () =>
    request<{ status: string }>("/api/auth/logout-all", null, {
      method: "POST",
    }),

  getLiveRoom: (actorOverride: string | null, roomId: string) =>
    request<LiveRoomSession>(`/api/live-rooms/${encodeURIComponent(roomId)}`, actorOverride),

  getMediaToken: (actorOverride: string | null, roomId: string) =>
    request<MediaToken>(
      `/api/live-rooms/${encodeURIComponent(roomId)}/media-token`,
      actorOverride,
      { method: "POST" }
    ),

  createWsTicket: (actorOverride: string | null, scope = "workspace") =>
    request<{ ticket: string; scope: string; expires_in: number }>(
      "/api/auth/ws-ticket",
      actorOverride,
      {
        method: "POST",
        body: JSON.stringify({ scope }),
      }
    ),

  authMe: () =>
    request<{ actor: Participant; workspace: Workspace }>("/api/auth/me", null),

  createInvite: (
    actorOverride: string | null,
    payload: {
      email: string;
      role: string;
      clearance_level: number;
      scopes: string[];
    }
  ) =>
    request<InviteCreated>("/api/auth/invites", actorOverride, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  forgotPassword: (email: string) =>
    request<{ status: string }>("/api/auth/forgot-password", null, {
      method: "POST",
      body: JSON.stringify({ email }),
    }),

  resetPassword: (payload: { token: string; new_password: string }) =>
    request<AuthSession>("/api/auth/reset-password", null, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  changePassword: (payload: { current_password: string; new_password: string }) =>
    request<AuthSession>("/api/auth/change-password", null, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  updateParticipant: (
    actorOverride: string | null,
    participantId: string,
    payload: ParticipantPatch
  ) =>
    request<Participant>(`/api/participants/${participantId}`, actorOverride, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),

  createResetLink: (actorOverride: string | null, participantId: string) =>
    request<{ reset_url_path: string }>(
      `/api/participants/${participantId}/reset-link`,
      actorOverride,
      { method: "POST" }
    ),

  lookupInvite: (token: string) =>
    request<InviteLookup>(`/api/auth/invites/${encodeURIComponent(token)}`, null),

  acceptInvite: (payload: {
    token: string;
    name: string;
    email: string;
    password: string;
  }) =>
    request<AuthSession>("/api/auth/accept-invite", null, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  // Workspace & Settings
  getWorkspace: (actorOverride: string | null) =>
    request<WorkspaceBootstrap>("/api/workspace", actorOverride),

  clearWorkspace: (actorOverride: string | null) =>
    request<{ status: string }>("/api/workspace/clear", actorOverride, {
      method: "POST",
    }),

  resetWorkspace: (actorOverride: string | null) =>
    request<{ status: string }>("/api/workspace/reset", actorOverride, {
      method: "POST",
    }),

  getSettings: (actorOverride: string | null) =>
    request<WorkspaceSettings>("/api/settings", actorOverride),

  patchSettings: (
    actorOverride: string | null,
    payload: {
      workspace_name?: string;
      ai_provider?: AIProviderName;
      ai_api_key?: string;
      ai_model?: string;
      ai_base_url?: string;
      ai_region?: string;
      webhook_secret?: string;
      smtp_host?: string;
      smtp_port?: number;
      smtp_user?: string;
      smtp_password?: string;
      smtp_from?: string;
      imap_host?: string;
      imap_port?: number;
      imap_user?: string;
      imap_password?: string;
    }
  ) =>
    request<WorkspaceSettings>("/api/settings", actorOverride, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),

  createParticipant: (
    actorOverride: string | null,
    payload: {
      kind: "human" | "agent";
      name: string;
      handle: string;
      email?: string;
      role: string;
      title: string;
      clearance_level: number;
      scopes: string[];
      avatar_color?: string;
    }
  ) =>
    request<Participant>("/api/participants", actorOverride, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  // Focus Feed
  getFocusFeed: (actorOverride: string | null) =>
    request<FocusFeedResponse>("/api/focus-feed", actorOverride),

  // Work Nodes & Mutations
  getWorkNodeDetail: (actorOverride: string | null, nodeId: string) =>
    request<WorkNodeDetail>(`/api/nodes/${nodeId}`, actorOverride),

  getWorkNodeLive: (actorOverride: string | null, nodeId: string) =>
    request<WorkNodeLive>(`/api/nodes/${nodeId}/live`, actorOverride),

  createWorkNode: (
    actorOverride: string | null,
    payload: {
      title: string;
      node_type: NodeType;
      parent_id?: string | null;
      priority: Priority;
      living_spec?: string;
      access_policy?: Partial<AccessPolicy>;
    }
  ) =>
    request<WorkNode>("/api/nodes", actorOverride, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  patchWorkNode: (
    actorOverride: string | null,
    nodeId: string,
    payload: {
      title?: string;
      status?: string;
      priority?: string;
      living_spec?: string;
      base_spec?: string;
      base_spec_version?: number | null;
      rationale?: string;
    }
  ) =>
    request<WorkNode>(`/api/nodes/${nodeId}`, actorOverride, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),

  draftNodeSpec: (
    actorOverride: string | null,
    nodeId: string,
    brief: string
  ) =>
    request<{ node: WorkNode; used_openrouter: boolean }>(
      `/api/nodes/${nodeId}/draft-spec`,
      actorOverride,
      {
        method: "POST",
        body: JSON.stringify({ brief }),
      }
    ),

  restoreSpecVersion: (
    actorOverride: string | null,
    nodeId: string,
    mutationId: string
  ) =>
    request<WorkNode>(
      `/api/nodes/${nodeId}/mutations/${mutationId}/restore`,
      actorOverride,
      { method: "POST" }
    ),

  deleteWorkNode: (actorOverride: string | null, nodeId: string) =>
    request<{ status: string; work_node_id: string }>(
      `/api/nodes/${nodeId}`,
      actorOverride,
      { method: "DELETE" }
    ),

  createNodeEdge: (
    actorOverride: string | null,
    sourceNodeId: string,
    targetNodeId: string,
    relationType: NodeEdge["relation_type"]
  ) =>
    request<NodeEdge>(`/api/nodes/${sourceNodeId}/edges`, actorOverride, {
      method: "POST",
      body: JSON.stringify({
        target_node_id: targetNodeId,
        relation_type: relationType,
      }),
    }),

  deleteNodeEdge: (
    actorOverride: string | null,
    nodeId: string,
    edgeId: string
  ) =>
    request<{ status: string; edge_id: string }>(
      `/api/nodes/${nodeId}/edges/${edgeId}`,
      actorOverride,
      { method: "DELETE" }
    ),

  // Attachments
  uploadAttachment: (
    actorOverride: string | null,
    nodeId: string,
    file: File,
    streamEventId?: string
  ) => {
    const fd = new FormData();
    fd.append("file", file);
    if (streamEventId) fd.append("stream_event_id", streamEventId);
    return request<Attachment>(`/api/nodes/${nodeId}/attachments`, actorOverride, {
      method: "POST",
      body: fd,
    });
  },

  deleteAttachment: (actorOverride: string | null, attachmentId: string) =>
    request<{ status: string; attachment_id: string }>(
      `/api/attachments/${attachmentId}`,
      actorOverride,
      { method: "DELETE" }
    ),

  downloadAttachment: async (
    actorOverride: string | null,
    attachmentId: string,
    filename: string
  ) => {
    const headers = new Headers();
    headers.set("X-Requested-With", "DecisionContext");
    if (actorOverride) {
      headers.set("X-Actor-Id", actorOverride);
    }
    const res = await fetch(`/api/attachments/${attachmentId}/download`, {
      headers,
      credentials: "include",
      cache: "no-store",
    });
    if (!res.ok) {
      throw new Error(`Download failed (${res.status})`);
    }
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  },

  // Stream & Approvals
  postStreamMessage: (
    actorOverride: string | null,
    nodeId: string,
    content: string,
    triggerAgents = true
  ) =>
    request<StreamPostResponse>(`/api/nodes/${nodeId}/stream`, actorOverride, {
      method: "POST",
      body: JSON.stringify({ content, trigger_agents: triggerAgents }),
    }),

  approveMutation: (
    actorOverride: string | null,
    mutationId: string,
    editedAfterState?: Record<string, unknown>,
    reviewNote?: string
  ) =>
    request<StateMutationLog>(
      `/api/focus-feed/mutations/${mutationId}/approve`,
      actorOverride,
      {
        method: "POST",
        body: JSON.stringify({
          edited_after_state: editedAfterState ?? null,
          review_note: reviewNote ?? null,
        }),
      }
    ),

  rejectMutation: (
    actorOverride: string | null,
    mutationId: string,
    reviewNote?: string
  ) =>
    request<StateMutationLog>(
      `/api/focus-feed/mutations/${mutationId}/reject`,
      actorOverride,
      {
        method: "POST",
        body: JSON.stringify({ review_note: reviewNote ?? null }),
      }
    ),

  /** Declines a waiting change, or keeps an approved one, and gives the person behind it a task. */
  sendBackMutation: (actorOverride: string | null, mutationId: string, reviewNote: string) =>
    request<ExecutionTask>(`/api/focus-feed/mutations/${mutationId}/send-back`, actorOverride, {
      method: "POST",
      body: JSON.stringify({ review_note: reviewNote }),
    }),

  /** Approves only what the reviewer saw; later arrivals keep waiting. */
  approveAllForEvent: (
    actorOverride: string | null,
    eventId: string,
    mutationIds: string[],
    reviewNotes: Record<string, string> = {}
  ) =>
    request<{ status: string; approved_mutation_ids: string[] }>(
      `/api/focus-feed/events/${eventId}/approve-all`,
      actorOverride,
      { method: "POST", body: JSON.stringify({ mutation_ids: mutationIds, review_notes: reviewNotes }) }
    ),

  resolveFocusEvent: (actorOverride: string | null, eventId: string) =>
    request<{ status: string; event_id: string }>(
      `/api/focus-feed/events/${eventId}/resolve`,
      actorOverride,
      { method: "POST" }
    ),

  steerFocusEvent: (
    actorOverride: string | null,
    eventId: string,
    instruction: string
  ) =>
    request<{
      steer_event: StreamEvent;
      new_proposal_event: StreamEvent;
      proposed_mutations: StateMutationLog[];
    }>(`/api/focus-feed/events/${eventId}/steer`, actorOverride, {
      method: "POST",
      body: JSON.stringify({ instruction }),
    }),

  escalateEventToLiveRoom: (actorOverride: string | null, eventId: string) =>
    request<LiveRoomSession>(
      `/api/focus-feed/events/${eventId}/escalate`,
      actorOverride,
      { method: "POST" }
    ),

  // Tasks
  listTasks: (actorOverride: string | null) =>
    request<ExecutionTask[]>("/api/tasks", actorOverride),

  createTask: (
    actorOverride: string | null,
    nodeId: string,
    payload: {
      title: string;
      description?: string;
      assignee_id?: string | null;
      priority?: Priority;
      approval_required?: boolean;
      risk_level?: "low" | "medium" | "high";
    }
  ) =>
    request<ExecutionTask>(`/api/nodes/${nodeId}/tasks`, actorOverride, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  patchTask: (
    actorOverride: string | null,
    taskId: string,
    payload: {
      status?: string;
      assignee_id?: string | null;
      title?: string;
      due_date?: string | null;
    }
  ) =>
    request<ExecutionTask>(`/api/tasks/${taskId}`, actorOverride, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),

  deleteTask: (actorOverride: string | null, taskId: string) =>
    request<{ status: string; task_id: string }>(
      `/api/tasks/${taskId}`,
      actorOverride,
      { method: "DELETE" }
    ),

  approveTaskGate: (actorOverride: string | null, taskId: string, reviewNote?: string) =>
    request<ExecutionTask>(`/api/tasks/${taskId}/approve`, actorOverride, {
      method: "POST",
      body: JSON.stringify({ review_note: reviewNote ?? null }),
    }),

  runTaskWithAgent: (actorOverride: string | null, taskId: string) =>
    request<{
      task: ExecutionTask;
      stream_event: StreamEvent;
      used_openrouter: boolean;
      error: string | null;
    }>(`/api/tasks/${taskId}/run-agent`, actorOverride, {
      method: "POST",
    }),

  // Live Rooms
  startOrJoinLiveRoom: (
    actorOverride: string | null,
    nodeId: string,
    payload?: { title?: string; initial_topic?: string }
  ) =>
    request<LiveRoomSession>(`/api/nodes/${nodeId}/live-room`, actorOverride, {
      method: "POST",
      body: JSON.stringify(payload || {}),
    }),

  addLiveRoomParticipant: (
    actorOverride: string | null,
    roomId: string,
    participantId: string
  ) =>
    request<LiveRoomSession>(
      `/api/live-rooms/${roomId}/participants`,
      actorOverride,
      {
        method: "POST",
        body: JSON.stringify({ participant_id: participantId }),
      }
    ),

  postLiveRoomTranscript: (
    actorOverride: string | null,
    roomId: string,
    text: string,
    speakerId?: string
  ) =>
    request<{
      room: LiveRoomSession;
      added_segment: Record<string, unknown>;
      agent_reply_segment: Record<string, unknown> | null;
      /** "queued": an explicit @agent question is answered in the background. */
      agent_reply_status: "queued" | "none";
      added_canvas_notes: Record<string, unknown>[];
      proposed_mutations: StateMutationLog[];
      proposed_tasks: ExecutionTask[];
    }>(`/api/live-rooms/${roomId}/transcript`, actorOverride, {
      method: "POST",
      body: JSON.stringify({ text, speaker_id: speakerId }),
    }),

  getNodeCatchUp: (actorOverride: string | null, nodeId: string, since?: string | null) =>
    // The panel marks the node seen itself once the brief is on screen.
    request<NodeCatchUp>(
      `/api/nodes/${encodeURIComponent(nodeId)}/catch-up?mark_seen=false${
        since ? `&since=${encodeURIComponent(since)}` : ""
      }`,
      actorOverride
    ),

  markNodeSeen: (actorOverride: string | null, nodeId: string) =>
    request<void>(`/api/nodes/${encodeURIComponent(nodeId)}/seen`, actorOverride, {
      method: "POST",
    }),

  summarizeNodeCatchUp: (actorOverride: string | null, nodeId: string, since: string | null) =>
    request<CatchUpSummary>(`/api/nodes/${encodeURIComponent(nodeId)}/catch-up/summary`, actorOverride, {
      method: "POST",
      body: JSON.stringify({ since }),
    }),

  summarizeLiveRoom: (actorOverride: string | null, roomId: string) =>
    request<LiveRoomSummaryOut>(`/api/live-rooms/${roomId}/summary`, actorOverride, {
      method: "POST",
    }),

  updateLiveRoomCanvas: (
    actorOverride: string | null,
    roomId: string,
    payload: {
      action: "add" | "toggle";
      note_id?: string;
      kind?: string;
      text?: string;
    }
  ) =>
    request<LiveRoomSession>(`/api/live-rooms/${roomId}/canvas`, actorOverride, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  endLiveRoom: (actorOverride: string | null, roomId: string) =>
    request<{ room: LiveRoomSession; summary_event: StreamEvent }>(
      `/api/live-rooms/${roomId}/end`,
      actorOverride,
      { method: "POST" }
    ),

  // External Bridge
  listBridgeMessages: (actorOverride: string | null) =>
    request<ExternalBridgeMessage[]>("/api/bridge/messages", actorOverride),

  /** Emails that matched no project. Empty for everyone but admins. */
  listUnmatchedEmails: (actorOverride: string | null) =>
    request<ExternalBridgeMessage[]>("/api/bridge/messages?unmatched=true", actorOverride),

  /** Admins choose the project for a message that matched none. */
  routeBridgeMessage: (actorOverride: string | null, messageId: string, workNodeId: string) =>
    request<ExternalBridgeMessage>(`/api/bridge/messages/${messageId}/route`, actorOverride, {
      method: "POST",
      body: JSON.stringify({ work_node_id: workNodeId }),
    }),

  ingestInboundBridge: (
    actorOverride: string | null,
    payload: {
      channel?: string;
      external_from: string;
      external_to?: string;
      subject: string;
      raw_body: string;
      preferred_node_id?: string | null;
    }
  ) =>
    request<{
      bridge_message: ExternalBridgeMessage;
      routed_node: WorkNodeSummary | null;
      stream_event: StreamEvent | null;
      proposed_mutations: StateMutationLog[];
    }>("/api/bridge/inbound", actorOverride, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  sendOutboundBridge: (
    actorOverride: string | null,
    payload: {
      work_node_id: string;
      external_to: string;
      subject: string;
      body: string;
      in_reply_to_event_id?: string | null;
    }
  ) =>
    request<{
      bridge_message: ExternalBridgeMessage;
      stream_event: StreamEvent;
    }>("/api/bridge/outbound", actorOverride, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  testAi: (actorOverride: string | null) =>
    request<{ ok: boolean; message: string }>(
      "/api/settings/test-ai",
      actorOverride,
      { method: "POST" }
    ),

  testSmtp: (actorOverride: string | null) =>
    request<{ ok: boolean; message: string }>(
      "/api/bridge/test-smtp",
      actorOverride,
      { method: "POST" }
    ),

  syncImap: (actorOverride: string | null) =>
    request<{ synced_count: number; bridge_message_ids: string[] }>(
      "/api/bridge/sync-imap",
      actorOverride,
      { method: "POST" }
    ),

  // Graph Query & MCP
  searchDecisions: (actorOverride: string | null, q: string) =>
    request<DecisionSearchHit[]>(
      `/api/search/decisions?q=${encodeURIComponent(q)}`,
      actorOverride
    ),

  queryGraph: (
    actorOverride: string | null,
    query: string,
    workNodeId?: string
  ) =>
    request<GuardrailQueryResponse>("/api/query", actorOverride, {
      method: "POST",
      body: JSON.stringify({ query, work_node_id: workNodeId ?? null }),
    }),

  listMcpTools: (actorOverride: string | null) =>
    request<{ tools: MCPToolDescriptor[] }>("/api/mcp/tools", actorOverride),

  // Local Device Agents (Claude Code, Codex, Cursor, Gemini CLI)
  listDeviceAgents: (actorOverride: string | null) =>
    request<DeviceAgentKey[]>("/api/device-agents", actorOverride),

  createDeviceAgent: (
    actorOverride: string | null,
    input: DeviceAgentCreateInput
  ) =>
    request<DeviceAgentProvisioned>("/api/device-agents", actorOverride, {
      method: "POST",
      body: JSON.stringify(input),
    }),

  rotateDeviceAgentKey: (actorOverride: string | null, keyId: string) =>
    request<DeviceAgentProvisioned>(
      `/api/device-agents/${encodeURIComponent(keyId)}/rotate`,
      actorOverride,
      { method: "POST" }
    ),

  revokeDeviceAgent: (actorOverride: string | null, keyId: string) =>
    request<DeviceAgentKey>(
      `/api/device-agents/${encodeURIComponent(keyId)}`,
      actorOverride,
      { method: "DELETE" }
    ),

  // Real-Time User Chat (DMs, Channels, Threads, Reactions, Huddles, Promote)
  listChatChannels: (actorOverride: string | null) =>
    request<ChatChannel[]>("/api/chat/channels", actorOverride),

  createChatChannel: (
    actorOverride: string | null,
    input: {
      kind: "dm" | "group" | "public";
      name?: string;
      topic?: string;
      member_ids: string[];
      linked_work_node_id?: string | null;
    }
  ) =>
    request<ChatChannel>("/api/chat/channels", actorOverride, {
      method: "POST",
      body: JSON.stringify(input),
    }),

  getChannelMessages: (
    actorOverride: string | null,
    channelId: string,
    parentMessageId?: string | null
  ) => {
    const qs = parentMessageId
      ? `?parent_message_id=${encodeURIComponent(parentMessageId)}`
      : "";
    return request<ChatMessage[]>(
      `/api/chat/channels/${encodeURIComponent(channelId)}/messages${qs}`,
      actorOverride
    );
  },

  sendChatMessage: (
    actorOverride: string | null,
    channelId: string,
    body: string,
    parentMessageId?: string | null
  ) =>
    request<ChatMessage>(
      `/api/chat/channels/${encodeURIComponent(channelId)}/messages`,
      actorOverride,
      {
        method: "POST",
        body: JSON.stringify({
          body,
          parent_message_id: parentMessageId ?? null,
        }),
      }
    ),

  editChatMessage: (
    actorOverride: string | null,
    messageId: string,
    body: string
  ) =>
    request<ChatMessage>(
      `/api/chat/messages/${encodeURIComponent(messageId)}`,
      actorOverride,
      { method: "PATCH", body: JSON.stringify({ body }) }
    ),

  deleteChatMessage: (actorOverride: string | null, messageId: string) =>
    request<ChatMessage>(
      `/api/chat/messages/${encodeURIComponent(messageId)}`,
      actorOverride,
      { method: "DELETE" }
    ),

  toggleChatReaction: (
    actorOverride: string | null,
    messageId: string,
    emoji: string
  ) =>
    request<ChatMessage>(
      `/api/chat/messages/${encodeURIComponent(messageId)}/reactions`,
      actorOverride,
      { method: "POST", body: JSON.stringify({ emoji }) }
    ),

  markChannelRead: (actorOverride: string | null, channelId: string) =>
    request<{ ok: boolean; channel_id: string; unread_count: number }>(
      `/api/chat/channels/${encodeURIComponent(channelId)}/read`,
      actorOverride,
      { method: "POST" }
    ),

  startChannelHuddle: (actorOverride: string | null, channelId: string) =>
    request<LiveRoomSession>(
      `/api/chat/channels/${encodeURIComponent(channelId)}/huddle`,
      actorOverride,
      { method: "POST" }
    ),

  promoteChatMessage: (
    actorOverride: string | null,
    messageId: string,
    input: ChatMessagePromoteInput
  ) =>
    request<ChatMessagePromoteResult>(
      `/api/chat/messages/${encodeURIComponent(messageId)}/promote`,
      actorOverride,
      { method: "POST", body: JSON.stringify(input) }
    ),

  getChatPresence: (actorOverride: string | null) =>
    request<{ online_participant_ids: string[] }>(
      "/api/chat/presence",
      actorOverride
    ),

  // Scheduled Meetings & Availability
  listMeetings: (
    actorOverride: string | null,
    params?: { work_node_id?: string; include_cancelled?: boolean }
  ) => {
    const qs = new URLSearchParams();
    if (params?.work_node_id) qs.set("work_node_id", params.work_node_id);
    if (params?.include_cancelled) qs.set("include_cancelled", "true");
    const suffix = qs.toString() ? `?${qs.toString()}` : "";
    return request<ScheduledMeeting[]>(`/api/meetings${suffix}`, actorOverride);
  },

  getMeetingAvailability: (
    actorOverride: string | null,
    participantIds: string[],
    date: string,
    durationMinutes = 30
  ) => {
    const qs = new URLSearchParams({
      participant_ids: participantIds.join(","),
      date,
      duration_minutes: String(durationMinutes),
      utc_offset_minutes: String(-new Date(`${date}T12:00:00`).getTimezoneOffset()),
    });
    return request<MeetingAvailability>(
      `/api/meetings/availability?${qs.toString()}`,
      actorOverride
    );
  },

  createMeeting: (actorOverride: string | null, input: MeetingCreateInput) =>
    request<ScheduledMeeting>("/api/meetings", actorOverride, {
      method: "POST",
      body: JSON.stringify(input),
    }),

  updateMeeting: (
    actorOverride: string | null,
    meetingId: string,
    patch: Partial<MeetingCreateInput> & { status?: string }
  ) =>
    request<ScheduledMeeting>(
      `/api/meetings/${encodeURIComponent(meetingId)}`,
      actorOverride,
      { method: "PATCH", body: JSON.stringify(patch) }
    ),

  rsvpMeeting: (
    actorOverride: string | null,
    meetingId: string,
    rsvp: "accepted" | "tentative" | "declined"
  ) =>
    request<ScheduledMeeting>(
      `/api/meetings/${encodeURIComponent(meetingId)}/rsvp`,
      actorOverride,
      { method: "POST", body: JSON.stringify({ rsvp }) }
    ),

  joinMeetingRoom: (actorOverride: string | null, meetingId: string) =>
    request<LiveRoomSession>(
      `/api/meetings/${encodeURIComponent(meetingId)}/join`,
      actorOverride,
      { method: "POST" }
    ),

  deleteMeeting: (actorOverride: string | null, meetingId: string) =>
    request<{ ok: boolean; deleted_id: string }>(
      `/api/meetings/${encodeURIComponent(meetingId)}`,
      actorOverride,
      { method: "DELETE" }
    ),

  downloadMeetingIcs: async (
    actorOverride: string | null,
    meetingId: string,
    title: string
  ) => {
    const headers = new Headers();
    if (actorOverride) headers.set("X-Actor-Id", actorOverride);
    const res = await fetch(
      `/api/meetings/${encodeURIComponent(meetingId)}/ics`,
      { credentials: "include", headers }
    );
    if (!res.ok) {
      throw new Error(`Unable to export calendar invite (${res.status})`);
    }
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    const slug =
      title
        .toLowerCase()
        .replace(/[^a-z0-9]+/g, "-")
        .replace(/^-|-$/g, "")
        .slice(0, 48) || "meeting";
    a.download = `${slug}.ics`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  },
};
