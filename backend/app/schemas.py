from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal
from pydantic import BaseModel, ConfigDict, Field, StringConstraints


Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=240)]
NodeTypeName = Literal["project", "feature", "incident", "client", "decision"]
NodeStatusName = Literal["active", "blocked", "review", "completed", "archived"]
TaskStatusName = Literal["proposed", "todo", "in_progress", "awaiting_approval", "blocked", "done", "rejected"]
PriorityName = Literal["p0", "p1", "p2", "p3"]
RiskName = Literal["low", "medium", "high"]
RelationName = Literal["blocks", "depends_on", "informs", "escalated_from", "relates_to"]


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class AccessPolicySchema(BaseModel):
    min_clearance: int = 1
    allowed_roles: list[str] = Field(default_factory=list)
    required_scopes: list[str] = Field(default_factory=list)
    explicit_allow_ids: list[str] = Field(default_factory=list)
    explicit_deny_ids: list[str] = Field(default_factory=list)


class ParticipantOut(ORMModel):
    id: str
    workspace_id: str
    kind: str
    name: str
    handle: str
    email: str | None = None
    role: str
    title: str
    avatar_color: str
    clearance_level: int
    scopes: list[str] = Field(default_factory=list)
    capabilities: list[str] = Field(default_factory=list)
    agent_config: dict[str, Any] = Field(default_factory=dict)
    is_active: bool
    created_at: datetime


class WorkspaceOut(ORMModel):
    id: str
    name: str
    slug: str
    settings: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class NodeEdgeOut(ORMModel):
    id: str
    workspace_id: str
    source_node_id: str
    target_node_id: str
    relation_type: str
    created_by_id: str | None = None
    created_at: datetime


class WorkNodeSummaryOut(ORMModel):
    id: str
    workspace_id: str
    parent_id: str | None = None
    node_type: str
    title: str
    slug: str
    status: str
    priority: str
    owner_id: str | None = None
    access_policy: dict[str, Any] = Field(default_factory=dict)
    spec_version: int
    state_summary: str
    key_decisions: list[Any] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime
    pending_mutations_count: int = 0
    open_tasks_count: int = 0
    awaiting_approval_tasks_count: int = 0
    active_live_room_id: str | None = None
    # Activity by others since the current actor last opened this node (catch-up badge).
    changes_since_view: int = 0


class WorkNodeOut(WorkNodeSummaryOut):
    living_spec: str


class StreamEventOut(ORMModel):
    id: str
    workspace_id: str
    work_node_id: str
    author_id: str | None = None
    event_type: str
    content: str
    summary: str | None = None
    metadata_json: dict[str, Any] = Field(default_factory=dict)
    requires_human_attention: bool
    attention_status: str
    attention_reason: str | None = None
    parent_event_id: str | None = None
    created_at: datetime


class ExecutionTaskOut(ORMModel):
    id: str
    workspace_id: str
    work_node_id: str
    title: str
    description: str
    assignee_id: str | None = None
    status: str
    priority: str
    dependencies: list[str] = Field(default_factory=list)
    approval_required: bool
    risk_level: str
    due_date: datetime | None = None
    agent_output: str | None = None
    approved_by_id: str | None = None
    approved_at: datetime | None = None
    source_event_id: str | None = None
    source_mutation_id: str | None = None
    created_by_id: str | None = None
    created_at: datetime
    updated_at: datetime


class StateMutationLogOut(ORMModel):
    id: str
    workspace_id: str
    work_node_id: str
    target_type: str
    target_id: str
    mutation_type: str
    actor_id: str | None = None
    source_event_id: str | None = None
    source_live_room_id: str | None = None
    title: str
    rationale: str
    before_state: dict[str, Any] = Field(default_factory=dict)
    after_state: dict[str, Any] = Field(default_factory=dict)
    diff_unified: str
    approval_status: str
    reviewed_by_id: str | None = None
    reviewed_at: datetime | None = None
    review_note: str | None = None
    created_at: datetime


class LiveRoomSessionOut(ORMModel):
    id: str
    workspace_id: str
    work_node_id: str | None = None
    chat_channel_id: str | None = None
    meeting_id: str | None = None
    title: str
    status: str
    started_by_id: str | None = None
    participant_ids: list[str] = Field(default_factory=list)
    transcript_segments: list[dict[str, Any]] = Field(default_factory=list)
    canvas_notes: list[dict[str, Any]] = Field(default_factory=list)
    webrtc_room_token: str
    started_at: datetime
    ended_at: datetime | None = None


class ExternalBridgeMessageOut(ORMModel):
    id: str
    workspace_id: str
    direction: str
    channel: str
    external_from: str
    external_to: str
    subject: str
    raw_body: str
    classified_intent: str
    urgency: str
    routed_work_node_id: str | None = None
    stream_event_id: str | None = None
    routing_confidence: float
    routing_rationale: str
    status: str
    created_at: datetime


class AttachmentOut(ORMModel):
    id: str
    workspace_id: str
    work_node_id: str
    stream_event_id: str | None = None
    uploaded_by_id: str | None = None
    filename: str
    content_type: str
    size_bytes: int
    extracted_text: str
    created_at: datetime


class WorkNodeDetailOut(BaseModel):
    node: WorkNodeOut
    edges: list[NodeEdgeOut]
    tasks: list[ExecutionTaskOut]
    stream_events: list[StreamEventOut]
    mutations: list[StateMutationLogOut]
    attachments: list[AttachmentOut] = Field(default_factory=list)
    active_live_room: LiveRoomSessionOut | None = None


class WorkspaceBootstrapOut(BaseModel):
    workspace: WorkspaceOut
    current_actor: ParticipantOut
    participants: list[ParticipantOut]
    work_nodes: list[WorkNodeSummaryOut]
    edges: list[NodeEdgeOut]
    focus_feed_count: int
    active_live_rooms: list[LiveRoomSessionOut] = Field(default_factory=list)


class WorkNodeCreateIn(BaseModel):
    title: Title
    node_type: NodeTypeName = "feature"
    parent_id: str | None = None
    priority: PriorityName = "p2"
    living_spec: str = ""
    access_policy: AccessPolicySchema | None = None


class WorkNodePatchIn(BaseModel):
    title: Title | None = None
    status: NodeStatusName | None = None
    priority: PriorityName | None = None
    living_spec: str | None = None
    # What the editor started from. Lets the server merge with changes saved in the meantime.
    base_spec: str | None = None
    base_spec_version: int | None = None
    access_policy: AccessPolicySchema | None = None
    rationale: str = "Direct human update"


class NodeEdgeCreateIn(BaseModel):
    target_node_id: str
    relation_type: RelationName = "relates_to"


class StreamPostIn(BaseModel):
    content: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50_000)]
    trigger_agents: bool = True
    parent_event_id: str | None = None


class StreamPostOut(BaseModel):
    human_event: StreamEventOut
    # Agent results arrive asynchronously via the `stream.agents_completed` realtime event.
    agents_status: Literal["none", "queued"] = "none"


ReviewNote = Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)]


class MutationApproveIn(BaseModel):
    """`review_note` is what the reviewer adds: it goes into the document or task, with their name."""

    edited_after_state: dict[str, Any] | None = None
    review_note: ReviewNote | None = None


class ApproveAllIn(BaseModel):
    """What the reviewer had on screen. Anything that arrived later keeps waiting."""

    mutation_ids: list[str] | None = None
    review_notes: dict[str, ReviewNote] = Field(default_factory=dict)


class MutationRejectIn(BaseModel):
    review_note: ReviewNote | None = None


class MutationSendBackIn(BaseModel):
    """What has to change. It becomes a task, so it can't be empty."""

    review_note: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


class TaskGateApproveIn(BaseModel):
    review_note: ReviewNote | None = None


class SteerRequestIn(BaseModel):
    instruction: str


class TaskCreateIn(BaseModel):
    title: Title
    description: str = ""
    assignee_id: str | None = None
    priority: PriorityName = "p2"
    dependencies: list[str] = Field(default_factory=list)
    approval_required: bool = False
    risk_level: RiskName = "low"


class TaskPatchIn(BaseModel):
    title: Title | None = None
    description: str | None = None
    assignee_id: str | None = None
    status: TaskStatusName | None = None
    priority: PriorityName | None = None
    approval_required: bool | None = None
    risk_level: RiskName | None = None
    due_date: datetime | None = None


class LiveRoomStartIn(BaseModel):
    title: str | None = None
    participant_ids: list[str] = Field(default_factory=list)
    initial_topic: str | None = None


class LiveRoomTranscriptIn(BaseModel):
    speaker_id: str | None = None
    text: str


class LiveRoomCanvasIn(BaseModel):
    action: str = "add"  # add | toggle
    note_id: str | None = None
    kind: str = "decision"  # decision | action | risk | spec_patch
    text: str = ""


class LiveRoomTranscriptOut(BaseModel):
    room: LiveRoomSessionOut
    added_segment: dict[str, Any]
    agent_reply_segment: dict[str, Any] | None = None
    # "queued" when an explicit @agent question is being answered in the background.
    agent_reply_status: str = "none"
    added_canvas_notes: list[dict[str, Any]] = Field(default_factory=list)
    proposed_mutations: list[StateMutationLogOut] = Field(default_factory=list)
    proposed_tasks: list[ExecutionTaskOut] = Field(default_factory=list)


class LiveRoomSummaryOut(BaseModel):
    room: LiveRoomSessionOut
    summary_segment: dict[str, Any]
    # True when nothing new was said since the last summary, so no LLM call was made.
    reused: bool = False


class BridgeInboundIn(BaseModel):
    channel: str = "email"
    external_from: str
    external_to: str = ""
    subject: str
    raw_body: str
    preferred_node_id: str | None = None


class BridgeRouteIn(BaseModel):
    work_node_id: str


class BridgeInboundOut(BaseModel):
    bridge_message: ExternalBridgeMessageOut
    routed_node: WorkNodeSummaryOut | None = None
    stream_event: StreamEventOut | None = None
    proposed_mutations: list[StateMutationLogOut] = Field(default_factory=list)


class BridgeOutboundIn(BaseModel):
    work_node_id: str
    external_to: str
    subject: str
    body: str
    in_reply_to_event_id: str | None = None


class GuardrailQueryIn(BaseModel):
    query: str
    work_node_id: str | None = None


class ProvenanceCitationOut(BaseModel):
    work_node_id: str
    work_node_title: str
    node_type: str
    mutation_id: str | None = None
    event_id: str | None = None
    excerpt: str
    timestamp: str


class SecurityAuditOut(BaseModel):
    actor_id: str
    actor_name: str
    actor_role: str
    clearance_level: int
    evaluated_nodes: int
    authorized_nodes: int
    redacted_count: int
    policy_enforced: bool = True


class GuardrailQueryOut(BaseModel):
    query: str
    answer: str
    citations: list[ProvenanceCitationOut] = Field(default_factory=list)
    security_audit: SecurityAuditOut


class FocusOriginOut(BaseModel):
    """What led to a proposal or gate: the message, email or meeting it came from."""

    kind: str  # message | email | meeting | session
    who: str
    text: str
    at: datetime


class FocusFeedItemOut(BaseModel):
    id: str
    item_kind: str  # approval_proposal | external_bridge | blocker | mention | approval_task
    work_node_id: str
    work_node_title: str
    work_node_type: str
    urgency: str
    title: str
    summary: str
    created_at: datetime
    stream_event: StreamEventOut | None = None
    pending_mutations: list[StateMutationLogOut] = Field(default_factory=list)
    proposed_tasks: list[ExecutionTaskOut] = Field(default_factory=list)
    approval_task: ExecutionTaskOut | None = None
    author: ParticipantOut | None = None
    origin: FocusOriginOut | None = None


class WorkNodeLiveOut(BaseModel):
    node: WorkNodeSummaryOut
    tasks: list[ExecutionTaskOut]
    focus_items: list[FocusFeedItemOut]


class FocusFeedOut(BaseModel):
    items: list[FocusFeedItemOut]
    total_open: int
    actor: ParticipantOut


class ParticipantCreateIn(BaseModel):
    kind: str = "human"  # human | agent
    name: str
    handle: str
    email: str | None = None
    role: str = "member"
    title: str = ""
    avatar_color: str = "#6366f1"
    clearance_level: int = 2
    scopes: list[str] = Field(default_factory=lambda: ["product", "engineering"])


class ParticipantPatchIn(BaseModel):
    role: Literal["member", "contractor", "admin", "owner"] | None = None
    clearance_level: int | None = Field(default=None, ge=1, le=4)
    is_active: bool | None = None


class PasswordChangeIn(BaseModel):
    current_password: str
    new_password: str


class PasswordForgotIn(BaseModel):
    email: str


class PasswordResetIn(BaseModel):
    token: str
    new_password: str


AIProviderName = Literal["openrouter", "bedrock", "custom"]


class AIProviderOut(BaseModel):
    key_saved: bool
    model: str


class AISettingsOut(BaseModel):
    provider: AIProviderName  # the one in use
    live: bool
    model: str
    error: str | None = None  # why the latest AI request failed, if it did
    address: str
    region: str
    custom_base_url: str
    providers: dict[AIProviderName, AIProviderOut]


class WorkspaceSettingsOut(BaseModel):
    workspace_id: str
    workspace_name: str
    workspace_slug: str
    ai: AISettingsOut
    openrouter_live: bool
    openrouter_key_saved: bool
    openrouter_model: str
    openrouter_error: str | None = None  # why the latest AI request failed, if it did
    openrouter_base_url: str
    smtp_configured: bool
    smtp_password_saved: bool = False
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_from: str = ""
    imap_configured: bool
    imap_password_saved: bool = False
    imap_host: str = ""
    imap_port: int = 993
    imap_user: str = ""
    webhook_url_path: str
    webhook_secret_enabled: bool


class WorkspaceSettingsPatchIn(BaseModel):
    workspace_name: str | None = None
    ai_provider: AIProviderName | None = None
    # These three are saved for ai_provider, or for the provider in use
    ai_api_key: str | None = None
    ai_model: str | None = None
    ai_base_url: str | None = None  # custom only
    ai_region: str | None = None  # bedrock only
    openrouter_api_key: str | None = None
    openrouter_model: str | None = None
    webhook_secret: str | None = None
    smtp_host: str | None = None
    smtp_port: int | None = None
    smtp_user: str | None = None
    smtp_password: str | None = None
    smtp_from: str | None = None
    imap_host: str | None = None
    imap_port: int | None = None
    imap_user: str | None = None
    imap_password: str | None = None


class SpecDraftIn(BaseModel):
    brief: str


class AuthRegisterIn(BaseModel):
    workspace_name: str
    name: str
    email: str
    password: str
    template: str = "product_launch"  # blank | product_launch | engineering_rfc | incident_response


class AuthLoginIn(BaseModel):
    email: str
    password: str


class AuthTokenOut(BaseModel):
    access_token: str
    expires_in: int = 900
    actor: ParticipantOut
    workspace: WorkspaceOut


class RefreshIn(BaseModel):
    refresh_token: str | None = None


class WsTicketIn(BaseModel):
    scope: str = "workspace"


class InviteCreateIn(BaseModel):
    email: str
    role: str = "member"
    clearance_level: int = 2
    scopes: list[str] = Field(default_factory=lambda: ["product", "engineering"])


class InviteAcceptIn(BaseModel):
    token: str
    name: str
    email: str
    password: str


class LiveRoomParticipantAddIn(BaseModel):
    participant_id: str


class BridgeWebhookIn(BaseModel):
    channel: str = "webhook"
    external_from: str | None = None
    sender: str | None = None
    from_email: str | None = Field(default=None, alias="from")
    external_to: str | None = None
    to: str | None = None
    subject: str = "External Webhook Event"
    raw_body: str | None = None
    body: str | None = None
    text: str | None = None
    preferred_node_id: str | None = None

    model_config = ConfigDict(populate_by_name=True, extra="ignore")



class DeviceAgentCreateIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    client_type: Literal[
        "claude_code", "codex", "antigravity", "cursor", "gemini_cli", "copilot", "opencode", "cline", "custom"
    ] = "claude_code"
    device_label: str = Field(default="", max_length=120)
    clearance_level: int = Field(default=2, ge=1, le=4)
    scopes: list[str] = Field(default_factory=lambda: ["read", "write", "propose"])
    expires_in_days: int | None = Field(default=90, ge=1, le=365)


class DeviceAgentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    workspace_id: str
    participant_id: str
    owner_participant_id: str | None = None
    name: str
    handle: str
    client_type: str
    device_label: str
    key_prefix: str
    scopes: list[str]
    clearance_level: int
    is_active: bool
    last_used_at: datetime | None = None
    last_client_ip: str = ""
    last_user_agent: str = ""
    expires_at: datetime | None = None
    revoked_at: datetime | None = None
    created_at: datetime


class DeviceAgentProvisionedOut(BaseModel):
    agent: DeviceAgentOut
    api_key: str
    mcp_http_url: str
    configs: dict[str, str]


class DeviceAgentPollOut(BaseModel):
    actor_id: str
    assigned_tasks: list[ExecutionTaskOut]
    mentions: list[StreamEventOut]



class ChatChannelCreateIn(BaseModel):
    kind: Literal["dm", "group", "public"] = "group"
    name: str = Field(default="", max_length=140)
    topic: str = Field(default="", max_length=300)
    member_ids: list[str] = Field(default_factory=list)
    linked_work_node_id: str | None = None


class ChatChannelOut(ORMModel):
    id: str
    workspace_id: str
    kind: str
    name: str
    topic: str
    dm_key: str | None = None
    linked_work_node_id: str | None = None
    linked_work_node_title: str | None = None
    created_by_id: str | None = None
    is_archived: bool = False
    last_message_at: datetime | None = None
    created_at: datetime
    member_ids: list[str] = Field(default_factory=list)
    unread_count: int = 0
    last_message_preview: str = ""
    last_message_author_id: str | None = None
    active_huddle_room_id: str | None = None


class ChatMessageCreateIn(BaseModel):
    body: str = Field(..., min_length=1, max_length=8000)
    parent_message_id: str | None = None


class ChatMessagePatchIn(BaseModel):
    body: str = Field(..., min_length=1, max_length=8000)


class MediaTokenOut(BaseModel):
    provider: Literal["livekit", "mesh"]
    room_name: str
    url: str | None = None
    token: str | None = None
    # Mesh only: STUN/TURN servers (with short-lived TURN credentials) for RTCPeerConnection.
    ice_servers: list[dict[str, Any]] = Field(default_factory=list)


class ChatReactionToggleIn(BaseModel):
    emoji: str = Field(..., min_length=1, max_length=16)


class ChatMessagePromoteIn(BaseModel):
    mode: Literal["work_node", "task"] = "work_node"
    title: str | None = Field(default=None, max_length=240)
    node_type: Literal["project", "feature", "incident", "client", "decision"] = "feature"
    target_work_node_id: str | None = None
    priority: Literal["p0", "p1", "p2", "p3"] = "p1"
    include_thread: bool = True


class ChatMessageOut(ORMModel):
    id: str
    workspace_id: str
    channel_id: str
    author_id: str | None = None
    parent_message_id: str | None = None
    body: str
    message_type: str
    reactions: dict[str, list[str]] = Field(default_factory=dict)
    metadata_json: dict[str, Any] = Field(default_factory=dict)
    edited_at: datetime | None = None
    deleted_at: datetime | None = None
    created_at: datetime
    reply_count: int = 0


class ChatMessagePromoteOut(BaseModel):
    mode: str
    work_node: WorkNodeSummaryOut | None = None
    task: ExecutionTaskOut | None = None
    system_message: ChatMessageOut


class ChatPresenceOut(BaseModel):
    online_participant_ids: list[str] = Field(default_factory=list)


class MeetingAttendeeOut(BaseModel):
    participant_id: str
    rsvp: str = "pending"
    responded_at: str | None = None


class MeetingCreateIn(BaseModel):
    title: Title
    agenda: str = Field(default="", max_length=4000)
    starts_at: datetime
    ends_at: datetime
    timezone: str = Field(default="UTC", max_length=64)
    recurrence_rule: Literal["none", "daily", "weekdays", "weekly", "biweekly", "monthly"] = "none"
    work_node_id: str | None = None
    chat_channel_id: str | None = None
    attendee_ids: list[str] = Field(default_factory=list)
    external_emails: list[str] = Field(default_factory=list)
    auto_record_summary: bool = True
    send_invites: bool = False


class MeetingPatchIn(BaseModel):
    title: Title | None = None
    agenda: str | None = Field(default=None, max_length=4000)
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    timezone: str | None = Field(default=None, max_length=64)
    recurrence_rule: Literal["none", "daily", "weekdays", "weekly", "biweekly", "monthly"] | None = None
    status: Literal["scheduled", "live", "completed", "cancelled"] | None = None
    work_node_id: str | None = None
    attendee_ids: list[str] | None = None
    external_emails: list[str] | None = None
    auto_record_summary: bool | None = None


class MeetingRsvpIn(BaseModel):
    rsvp: Literal["accepted", "tentative", "declined"]


class MeetingOccurrenceOut(BaseModel):
    starts_at: datetime
    ends_at: datetime


class ScheduledMeetingOut(ORMModel):
    id: str
    workspace_id: str
    work_node_id: str | None = None
    work_node_title: str | None = None
    chat_channel_id: str | None = None
    live_room_id: str | None = None
    organizer_id: str | None = None
    title: str
    agenda: str
    starts_at: datetime
    ends_at: datetime
    timezone: str
    recurrence_rule: str
    status: str
    attendees: list[MeetingAttendeeOut] = Field(default_factory=list)
    external_emails: list[str] = Field(default_factory=list)
    auto_record_summary: bool
    # `starts_at` is the first of a series; these are the current or next one, and those from
    # four weeks ago to nine weeks ahead.
    next_starts_at: datetime
    next_ends_at: datetime
    occurrences: list[MeetingOccurrenceOut] = Field(default_factory=list)
    invites_sent: bool = False
    has_conflict: bool = False
    conflicting_meeting_ids: list[str] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class AvailabilitySlotOut(BaseModel):
    starts_at: datetime
    ends_at: datetime


class MeetingAvailabilityOut(BaseModel):
    date: str
    duration_minutes: int
    busy_intervals: list[AvailabilitySlotOut] = Field(default_factory=list)
    free_slots: list[AvailabilitySlotOut] = Field(default_factory=list)


class CatchUpItemOut(BaseModel):
    kind: str  # approval | task_gate | mention | email | assigned | decision | task_done | task_new | meeting | message
    title: str
    detail: str = ""
    actor_id: str | None = None
    at: datetime
    ref_type: str  # mutation | task | event
    ref_id: str
    diff_unified: str = ""  # approval only: the exact change being approved, never truncated
    description: str = ""  # task_gate only: what the task will do


class CatchUpSpecChangeOut(BaseModel):
    from_version: int
    to_version: int
    change_titles: list[str] = Field(default_factory=list)
    diff_unified: str = ""
    diff_truncated: bool = False


class NodeCatchUpOut(BaseModel):
    work_node_id: str
    since: datetime | None = None
    first_visit: bool = False
    generated_at: datetime
    changes: str = ""
    headline: str
    total_changes: int = 0
    needs_you: list[CatchUpItemOut] = Field(default_factory=list)
    spec_change: CatchUpSpecChangeOut | None = None
    decisions: list[CatchUpItemOut] = Field(default_factory=list)
    tasks_done: list[CatchUpItemOut] = Field(default_factory=list)
    tasks_new: list[CatchUpItemOut] = Field(default_factory=list)
    meetings: list[CatchUpItemOut] = Field(default_factory=list)
    emails: list[CatchUpItemOut] = Field(default_factory=list)
    discussion_count: int = 0
    discussion_people: list[str] = Field(default_factory=list)
    discussion_highlights: list[CatchUpItemOut] = Field(default_factory=list)


class DecisionSearchHitOut(BaseModel):
    mutation_id: str
    work_node_id: str
    work_node_title: str
    title: str
    rationale: str = ""
    review_note: str | None = None
    approval_status: str  # approved | rejected
    reviewed_by_name: str | None = None
    decided_at: datetime


class CatchUpSummaryIn(BaseModel):
    since: datetime | None = None


class CatchUpSummaryOut(BaseModel):
    work_node_id: str
    since: datetime | None = None
    summary: str
    used_llm: bool = False
