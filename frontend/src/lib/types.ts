export type ParticipantKind = "human" | "agent";
export type NodeType = "project" | "feature" | "incident" | "client" | "decision";
export type NodeStatus = "active" | "blocked" | "review" | "completed" | "archived";
export type Priority = "p0" | "p1" | "p2" | "p3";
export type TaskStatus =
  | "proposed"
  | "todo"
  | "in_progress"
  | "awaiting_approval"
  | "blocked"
  | "done"
  | "rejected";
export type ApprovalStatus =
  | "auto_applied"
  | "pending_approval"
  | "approved"
  | "rejected";

export interface Participant {
  id: string;
  workspace_id: string;
  kind: ParticipantKind;
  name: string;
  handle: string;
  email: string | null;
  role: string;
  title: string;
  avatar_color: string;
  clearance_level: number;
  scopes: string[];
  capabilities: string[];
  agent_config: Record<string, unknown>;
  is_active: boolean;
  created_at: string;
}

export interface Workspace {
  id: string;
  name: string;
  slug: string;
  settings: Record<string, unknown>;
  created_at: string;
}

export interface AuthSession {
  access_token: string;
  expires_in?: number;
  actor: Participant;
  workspace: Workspace;
}

export interface ParticipantPatch {
  role?: string;
  clearance_level?: number;
  is_active?: boolean;
}

export interface InviteLookup {
  workspace_name: string;
  email: string;
  role: string;
  clearance_level: number;
  valid: boolean;
}

export interface InviteCreated {
  invite_id: string;
  token: string;
  email: string;
  invite_url_path: string;
  expires_at: string;
}

export interface AccessPolicy {
  min_clearance: number;
  allowed_roles: string[];
  required_scopes: string[];
  explicit_allow_ids: string[];
  explicit_deny_ids: string[];
}

export interface WorkNodeSummary {
  id: string;
  workspace_id: string;
  parent_id: string | null;
  node_type: NodeType;
  title: string;
  slug: string;
  status: NodeStatus;
  priority: Priority;
  owner_id: string | null;
  access_policy: Partial<AccessPolicy>;
  spec_version: number;
  state_summary: string;
  key_decisions: string[];
  created_at: string;
  updated_at: string;
  pending_mutations_count: number;
  open_tasks_count: number;
  awaiting_approval_tasks_count: number;
  active_live_room_id: string | null;
  /** Activity by others since you last opened this node. */
  changes_since_view?: number;
}

export interface WorkNode extends WorkNodeSummary {
  living_spec: string;
}

export interface NodeEdge {
  id: string;
  workspace_id: string;
  source_node_id: string;
  target_node_id: string;
  relation_type: "blocks" | "depends_on" | "informs" | "escalated_from" | "relates_to";
  created_by_id: string | null;
  created_at: string;
}

export interface StreamEvent {
  id: string;
  workspace_id: string;
  work_node_id: string;
  author_id: string | null;
  event_type:
    | "message"
    | "agent_proposal"
    | "agent_response"
    | "external_email_in"
    | "external_email_out"
    | "live_room_summary"
    | "system_audit";
  content: string;
  summary: string | null;
  metadata_json: Record<string, unknown>;
  requires_human_attention: boolean;
  attention_status: "none" | "open" | "resolved" | "escalated";
  attention_reason: string | null;
  parent_event_id: string | null;
  created_at: string;
}

export interface ExecutionTask {
  id: string;
  workspace_id: string;
  work_node_id: string;
  title: string;
  description: string;
  assignee_id: string | null;
  status: TaskStatus;
  priority: Priority;
  dependencies: string[];
  approval_required: boolean;
  risk_level: "low" | "medium" | "high";
  due_date: string | null;
  agent_output: string | null;
  approved_by_id: string | null;
  approved_at: string | null;
  source_event_id: string | null;
  source_mutation_id: string | null;
  created_by_id: string | null;
  created_at: string;
  updated_at: string;
}

export interface Attachment {
  id: string;
  workspace_id: string;
  work_node_id: string;
  stream_event_id: string | null;
  uploaded_by_id: string | null;
  filename: string;
  content_type: string;
  size_bytes: number;
  extracted_text: string;
  created_at: string;
}

export interface StateMutationLog {
  id: string;
  workspace_id: string;
  work_node_id: string;
  target_type: "living_spec" | "execution_task" | "work_node_meta" | "state_summary";
  target_id: string;
  mutation_type: string;
  actor_id: string | null;
  source_event_id: string | null;
  source_live_room_id: string | null;
  title: string;
  rationale: string;
  before_state: Record<string, unknown>;
  after_state: Record<string, unknown>;
  diff_unified: string;
  approval_status: ApprovalStatus;
  reviewed_by_id: string | null;
  reviewed_at: string | null;
  review_note: string | null;
  created_at: string;
}

export interface TranscriptSegment {
  id: string;
  speaker_id: string;
  speaker_name: string;
  text: string;
  citations?: ProvenanceCitation[];
  timestamp: string;
  /** "summary" for on-demand summaries, "agent_reply" for @agent answers. */
  kind?: "summary" | "agent_reply";
  summary?: string;
  decisions?: string[];
  action_items?: string[];
  covered_until?: number;
}

export interface CanvasNote {
  id: string;
  kind: "decision" | "action" | "risk" | "spec_patch";
  text: string;
  author_id: string;
  resolved: boolean;
  created_at: string;
}

/** Mirrors backend MediaTokenOut: which transport carries call audio/video. */
export interface MediaToken {
  provider: "livekit" | "mesh";
  room_name: string;
  url: string | null;
  token: string | null;
  /** Mesh only: STUN/TURN servers with short-lived TURN credentials. */
  ice_servers?: RTCIceServer[];
}

export interface LiveRoomSession {
  id: string;
  workspace_id: string;
  work_node_id: string | null;
  chat_channel_id?: string | null;
  meeting_id?: string | null;
  title: string;
  status: "active" | "ended";
  started_by_id: string | null;
  participant_ids: string[];
  transcript_segments: TranscriptSegment[];
  canvas_notes: CanvasNote[];
  webrtc_room_token: string;
  started_at: string;
  ended_at: string | null;
}

export interface ExternalBridgeMessage {
  id: string;
  workspace_id: string;
  direction: "inbound" | "outbound";
  channel: string;
  external_from: string;
  external_to: string;
  subject: string;
  raw_body: string;
  classified_intent: string;
  urgency: string;
  routed_work_node_id: string | null;
  stream_event_id: string | null;
  routing_confidence: number;
  routing_rationale: string;
  status: string;
  created_at: string;
}

export interface FocusOrigin {
  kind: "message" | "email" | "meeting" | "session";
  who: string;
  text: string;
  at: string;
}

export interface FocusFeedItem {
  id: string;
  item_kind:
    | "approval_proposal"
    | "external_bridge"
    | "blocker"
    | "mention"
    | "approval_task";
  work_node_id: string;
  work_node_title: string;
  work_node_type: NodeType;
  urgency: string;
  title: string;
  summary: string;
  created_at: string;
  stream_event: StreamEvent | null;
  pending_mutations: StateMutationLog[];
  proposed_tasks: ExecutionTask[];
  approval_task: ExecutionTask | null;
  author: Participant | null;
  /** The message, email or meeting this came from. */
  origin: FocusOrigin | null;
}

export interface FocusFeedResponse {
  items: FocusFeedItem[];
  total_open: number;
  actor: Participant;
}

export interface WorkspaceBootstrap {
  workspace: Workspace;
  current_actor: Participant;
  participants: Participant[];
  work_nodes: WorkNodeSummary[];
  edges: NodeEdge[];
  focus_feed_count: number;
  active_live_rooms: LiveRoomSession[];
}

/** One node's summary, tasks and Focus Feed items: what a client refreshes after a realtime event. */
export interface WorkNodeLive {
  node: WorkNodeSummary;
  tasks: ExecutionTask[];
  focus_items: FocusFeedItem[];
}

export interface WorkNodeDetail {
  node: WorkNode;
  edges: NodeEdge[];
  tasks: ExecutionTask[];
  stream_events: StreamEvent[];
  mutations: StateMutationLog[];
  attachments: Attachment[];
  active_live_room: LiveRoomSession | null;
}

export interface StreamPostResponse {
  human_event: StreamEvent;
  /** Agent results arrive later via the `stream.agents_completed` realtime event. */
  agents_status: "none" | "queued";
}

export interface ProvenanceCitation {
  work_node_id: string;
  work_node_title: string;
  node_type: string;
  mutation_id: string | null;
  event_id: string | null;
  excerpt: string;
  timestamp: string;
}

export interface SecurityAudit {
  actor_id: string;
  actor_name: string;
  actor_role: string;
  clearance_level: number;
  evaluated_nodes: number;
  authorized_nodes: number;
  redacted_count: number;
  policy_enforced: boolean;
}

export interface GuardrailQueryResponse {
  query: string;
  answer: string;
  citations: ProvenanceCitation[];
  security_audit: SecurityAudit;
}

export interface MCPToolDescriptor {
  id: string;
  server: string;
  name: string;
  description: string;
  status: string;
  risk_level: string;
  scopes_required: string[];
}

export type AIProviderName = "openrouter" | "bedrock" | "custom";

export interface AISettings {
  /** The one in use. */
  provider: AIProviderName;
  live: boolean;
  model: string;
  /** Why the latest AI request failed, if it did. */
  error?: string | null;
  address: string;
  region: string;
  custom_base_url: string;
  providers: Record<AIProviderName, { key_saved: boolean; model: string }>;
}

export interface WorkspaceSettings {
  workspace_id: string;
  workspace_name: string;
  workspace_slug: string;
  ai: AISettings;
  smtp_configured: boolean;
  smtp_password_saved?: boolean;
  smtp_host: string;
  smtp_port: number;
  smtp_user: string;
  smtp_from: string;
  imap_configured: boolean;
  imap_password_saved?: boolean;
  imap_host: string;
  imap_port: number;
  imap_user: string;
  webhook_url_path: string;
  webhook_secret_enabled: boolean;
}

export type DeviceAgentClientType =
  | "claude_code"
  | "codex"
  | "cursor"
  | "gemini_cli"
  | "antigravity"
  | "copilot"
  | "opencode"
  | "cline"
  | "custom";

export interface DeviceAgentKey {
  id: string;
  workspace_id: string;
  participant_id: string;
  owner_participant_id?: string | null;
  name: string;
  handle: string;
  client_type: DeviceAgentClientType | string;
  device_label: string;
  key_prefix: string;
  scopes: string[];
  clearance_level: number;
  is_active: boolean;
  last_used_at?: string | null;
  last_client_ip: string;
  last_user_agent: string;
  expires_at?: string | null;
  revoked_at?: string | null;
  created_at: string;
}

export interface DeviceAgentCreateInput {
  name: string;
  client_type: DeviceAgentClientType;
  device_label: string;
  clearance_level: number;
  scopes: string[];
  expires_in_days: number | null;
}

export interface DeviceAgentProvisioned {
  agent: DeviceAgentKey;
  api_key: string;
  mcp_http_url: string;
  configs: Record<string, string>;
}


export type ChatChannelKind = "dm" | "group" | "public";

export interface ChatChannel {
  id: string;
  workspace_id: string;
  kind: ChatChannelKind | string;
  name: string;
  topic: string;
  dm_key?: string | null;
  linked_work_node_id?: string | null;
  linked_work_node_title?: string | null;
  created_by_id?: string | null;
  is_archived: boolean;
  last_message_at?: string | null;
  created_at: string;
  member_ids: string[];
  unread_count: number;
  last_message_preview: string;
  last_message_author_id?: string | null;
  active_huddle_room_id?: string | null;
}

export interface ChatMessage {
  id: string;
  workspace_id: string;
  channel_id: string;
  author_id?: string | null;
  parent_message_id?: string | null;
  body: string;
  message_type: string;
  reactions: Record<string, string[]>;
  metadata_json: Record<string, unknown>;
  edited_at?: string | null;
  deleted_at?: string | null;
  created_at: string;
  reply_count: number;
}

export interface ChatMessagePromoteInput {
  mode: "work_node" | "task";
  title?: string;
  node_type?: NodeType;
  target_work_node_id?: string;
  priority?: Priority;
  include_thread?: boolean;
}

export interface ChatMessagePromoteResult {
  mode: "work_node" | "task";
  work_node?: WorkNodeSummary | null;
  task?: ExecutionTask | null;
  system_message: ChatMessage;
}

export type MeetingRecurrence =
  | "none"
  | "daily"
  | "weekdays"
  | "weekly"
  | "biweekly"
  | "monthly";

export interface MeetingAttendee {
  participant_id: string;
  rsvp: "pending" | "accepted" | "tentative" | "declined" | string;
  responded_at?: string | null;
}

export interface ScheduledMeeting {
  id: string;
  workspace_id: string;
  work_node_id?: string | null;
  work_node_title?: string | null;
  chat_channel_id?: string | null;
  live_room_id?: string | null;
  organizer_id?: string | null;
  title: string;
  agenda: string;
  starts_at: string;
  ends_at: string;
  timezone: string;
  recurrence_rule: MeetingRecurrence | string;
  status: "scheduled" | "live" | "completed" | "cancelled" | string;
  attendees: MeetingAttendee[];
  external_emails: string[];
  auto_record_summary: boolean;
  /** The current or next one of a series; `starts_at` is the first. */
  next_starts_at: string;
  next_ends_at: string;
  occurrences: AvailabilitySlot[];
  invites_sent: boolean;
  has_conflict: boolean;
  conflicting_meeting_ids: string[];
  created_at: string;
  updated_at: string;
}

export interface MeetingCreateInput {
  title: string;
  agenda?: string;
  starts_at: string;
  ends_at: string;
  timezone?: string;
  recurrence_rule?: MeetingRecurrence;
  work_node_id?: string | null;
  chat_channel_id?: string | null;
  attendee_ids?: string[];
  external_emails?: string[];
  auto_record_summary?: boolean;
  send_invites?: boolean;
}

export interface AvailabilitySlot {
  starts_at: string;
  ends_at: string;
}

export interface MeetingAvailability {
  date: string;
  duration_minutes: number;
  busy_intervals: AvailabilitySlot[];
  free_slots: AvailabilitySlot[];
}

export interface LiveRoomSummaryOut {
  room: LiveRoomSession;
  summary_segment: TranscriptSegment;
  /** True when nothing new was said since the last summary (no LLM call made). */
  reused: boolean;
}

export interface CatchUpItem {
  kind:
    | "approval"
    | "task_gate"
    | "mention"
    | "email"
    | "assigned"
    | "decision"
    | "task_done"
    | "task_new"
    | "meeting"
    | "message";
  title: string;
  detail: string;
  actor_id: string | null;
  at: string;
  ref_type: "mutation" | "task" | "event";
  ref_id: string;
  /** approval only: the exact change being approved. */
  diff_unified: string;
  /** task_gate only: what the task will do. */
  description: string;
}

export interface NodeCatchUp {
  work_node_id: string;
  since: string | null;
  first_visit: boolean;
  generated_at: string;
  /** What happened, without what still needs the reader. */
  changes: string;
  headline: string;
  total_changes: number;
  needs_you: CatchUpItem[];
  spec_change: {
    from_version: number;
    to_version: number;
    change_titles: string[];
    diff_unified: string;
    diff_truncated: boolean;
  } | null;
  decisions: CatchUpItem[];
  tasks_done: CatchUpItem[];
  tasks_new: CatchUpItem[];
  meetings: CatchUpItem[];
  emails: CatchUpItem[];
  discussion_count: number;
  discussion_people: string[];
  discussion_highlights: CatchUpItem[];
}

export interface DecisionSearchHit {
  mutation_id: string;
  work_node_id: string;
  work_node_title: string;
  title: string;
  rationale: string;
  review_note: string | null;
  approval_status: "approved" | "rejected";
  reviewed_by_name: string | null;
  decided_at: string;
}

export interface CatchUpSummary {
  work_node_id: string;
  since: string | null;
  summary: string;
  used_llm: boolean;
}
