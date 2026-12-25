-- DecisionContext Unified Living State Graph Schema (PostgreSQL 16 + pgvector + Row-Level Security)
-- Replaces Slack, Email, Confluence, Jira, and Zoom with a single relational/graph state engine.

CREATE EXTENSION IF NOT EXISTS "pgcrypto";
CREATE EXTENSION IF NOT EXISTS "vector";

-- ---------------------------------------------------------------------------
-- 1. Workspaces & Unified Participants (Humans + Autonomous AI Agents)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS workspaces (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    slug TEXT NOT NULL UNIQUE,
    settings JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS participants (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK (kind IN ('human', 'agent')),
    name TEXT NOT NULL,
    handle TEXT NOT NULL,
    email TEXT,
    password_hash TEXT,
    role TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    avatar_color TEXT NOT NULL DEFAULT '#6366f1',
    clearance_level INTEGER NOT NULL DEFAULT 1 CHECK (clearance_level BETWEEN 1 AND 4),
    scopes JSONB NOT NULL DEFAULT '[]'::jsonb,
    capabilities JSONB NOT NULL DEFAULT '[]'::jsonb,
    agent_config JSONB NOT NULL DEFAULT '{}'::jsonb,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (workspace_id, handle)
);

CREATE INDEX IF NOT EXISTS idx_participants_workspace ON participants(workspace_id, kind);

-- ---------------------------------------------------------------------------
-- 2. WorkNodes (Core Unified Graph Unit) & Typed Cross-Node Edges
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS work_nodes (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    parent_id TEXT REFERENCES work_nodes(id) ON DELETE SET NULL,
    node_type TEXT NOT NULL CHECK (node_type IN ('project', 'feature', 'incident', 'client', 'decision')),
    title TEXT NOT NULL,
    slug TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'blocked', 'review', 'completed', 'archived')),
    priority TEXT NOT NULL DEFAULT 'p2' CHECK (priority IN ('p0', 'p1', 'p2', 'p3')),
    owner_id TEXT REFERENCES participants(id) ON DELETE SET NULL,
    access_policy JSONB NOT NULL DEFAULT '{"min_clearance": 1, "allowed_roles": [], "required_scopes": [], "explicit_allow_ids": [], "explicit_deny_ids": []}'::jsonb,
    living_spec TEXT NOT NULL DEFAULT '',
    spec_version INTEGER NOT NULL DEFAULT 1,
    state_summary TEXT NOT NULL DEFAULT '',
    key_decisions JSONB NOT NULL DEFAULT '[]'::jsonb,
    embedding vector(384),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_work_nodes_workspace ON work_nodes(workspace_id, parent_id);
CREATE INDEX IF NOT EXISTS idx_work_nodes_status ON work_nodes(workspace_id, status, priority);
CREATE INDEX IF NOT EXISTS idx_work_nodes_embedding_hnsw
    ON work_nodes USING hnsw (embedding vector_cosine_ops);

CREATE TABLE IF NOT EXISTS node_edges (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    source_node_id TEXT NOT NULL REFERENCES work_nodes(id) ON DELETE CASCADE,
    target_node_id TEXT NOT NULL REFERENCES work_nodes(id) ON DELETE CASCADE,
    relation_type TEXT NOT NULL CHECK (relation_type IN ('blocks', 'depends_on', 'informs', 'escalated_from', 'relates_to')),
    created_by_id TEXT REFERENCES participants(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (source_node_id, target_node_id, relation_type)
);

-- ---------------------------------------------------------------------------
-- 3. StreamEvents (Anchored Human + Agent + External Bridge Communication)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS stream_events (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    work_node_id TEXT NOT NULL REFERENCES work_nodes(id) ON DELETE CASCADE,
    author_id TEXT REFERENCES participants(id) ON DELETE SET NULL,
    event_type TEXT NOT NULL CHECK (
        event_type IN (
            'message',
            'agent_proposal',
            'agent_response',
            'external_email_in',
            'external_email_out',
            'live_room_summary',
            'system_audit'
        )
    ),
    content TEXT NOT NULL,
    summary TEXT,
    metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    requires_human_attention BOOLEAN NOT NULL DEFAULT FALSE,
    attention_status TEXT NOT NULL DEFAULT 'none' CHECK (attention_status IN ('none', 'open', 'resolved', 'escalated')),
    attention_reason TEXT,
    parent_event_id TEXT REFERENCES stream_events(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_stream_events_node_created ON stream_events(work_node_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_stream_events_attention ON stream_events(workspace_id, requires_human_attention, attention_status);

-- ---------------------------------------------------------------------------
-- 4. ExecutionTasks (Human & Agent Actionable Sub-Tasks)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS execution_tasks (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    work_node_id TEXT NOT NULL REFERENCES work_nodes(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    assignee_id TEXT REFERENCES participants(id) ON DELETE SET NULL,
    status TEXT NOT NULL DEFAULT 'todo' CHECK (
        status IN ('proposed', 'todo', 'in_progress', 'awaiting_approval', 'blocked', 'done', 'rejected')
    ),
    priority TEXT NOT NULL DEFAULT 'p2' CHECK (priority IN ('p0', 'p1', 'p2', 'p3')),
    dependencies JSONB NOT NULL DEFAULT '[]'::jsonb,
    approval_required BOOLEAN NOT NULL DEFAULT FALSE,
    risk_level TEXT NOT NULL DEFAULT 'low' CHECK (risk_level IN ('low', 'medium', 'high')),
    due_date TIMESTAMPTZ,
    agent_output TEXT,
    approved_by_id TEXT REFERENCES participants(id) ON DELETE SET NULL,
    approved_at TIMESTAMPTZ,
    source_event_id TEXT REFERENCES stream_events(id) ON DELETE SET NULL,
    source_mutation_id TEXT,
    created_by_id TEXT REFERENCES participants(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_execution_tasks_node ON execution_tasks(work_node_id, status);
CREATE INDEX IF NOT EXISTS idx_execution_tasks_assignee ON execution_tasks(assignee_id, status);

-- ---------------------------------------------------------------------------
-- 5. LiveRoomSessions (In-Context Voice/Video + Shared Canvas)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS live_room_sessions (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    work_node_id TEXT REFERENCES work_nodes(id) ON DELETE CASCADE,
    chat_channel_id TEXT,
    meeting_id TEXT,
    title TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'ended')),
    started_by_id TEXT REFERENCES participants(id) ON DELETE SET NULL,
    participant_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
    transcript_segments JSONB NOT NULL DEFAULT '[]'::jsonb,
    canvas_notes JSONB NOT NULL DEFAULT '[]'::jsonb,
    webrtc_room_token TEXT NOT NULL DEFAULT '',
    started_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    ended_at TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_live_rooms_node ON live_room_sessions(work_node_id, status);
CREATE INDEX IF NOT EXISTS idx_live_rooms_channel ON live_room_sessions(chat_channel_id, status);
CREATE INDEX IF NOT EXISTS idx_live_rooms_meeting ON live_room_sessions(meeting_id, status);

-- ---------------------------------------------------------------------------
-- 6. StateMutationLog (Immutable Provenance Ledger)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS state_mutation_logs (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    work_node_id TEXT NOT NULL REFERENCES work_nodes(id) ON DELETE CASCADE,
    target_type TEXT NOT NULL CHECK (target_type IN ('living_spec', 'execution_task', 'work_node_meta', 'state_summary')),
    target_id TEXT NOT NULL,
    mutation_type TEXT NOT NULL CHECK (
        mutation_type IN (
            'spec_patch',
            'task_create',
            'task_update',
            'task_approve',
            'status_change',
            'summary_refresh',
            'node_create'
        )
    ),
    actor_id TEXT REFERENCES participants(id) ON DELETE SET NULL,
    source_event_id TEXT REFERENCES stream_events(id) ON DELETE SET NULL,
    source_live_room_id TEXT REFERENCES live_room_sessions(id) ON DELETE SET NULL,
    title TEXT NOT NULL,
    rationale TEXT NOT NULL DEFAULT '',
    before_state JSONB NOT NULL DEFAULT '{}'::jsonb,
    after_state JSONB NOT NULL DEFAULT '{}'::jsonb,
    diff_unified TEXT NOT NULL DEFAULT '',
    approval_status TEXT NOT NULL DEFAULT 'auto_applied' CHECK (
        approval_status IN ('auto_applied', 'pending_approval', 'approved', 'rejected')
    ),
    reviewed_by_id TEXT REFERENCES participants(id) ON DELETE SET NULL,
    reviewed_at TIMESTAMPTZ,
    review_note TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_state_mutations_node ON state_mutation_logs(work_node_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_state_mutations_approval ON state_mutation_logs(workspace_id, approval_status);

-- ---------------------------------------------------------------------------
-- 7. ExternalBridgeMessages (Zero-Inbox Inbound/Outbound Gateway)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS external_bridge_messages (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    direction TEXT NOT NULL CHECK (direction IN ('inbound', 'outbound')),
    channel TEXT NOT NULL DEFAULT 'email' CHECK (channel IN ('email', 'webhook', 'vendor_alert')),
    external_from TEXT NOT NULL,
    external_to TEXT NOT NULL,
    subject TEXT NOT NULL,
    raw_body TEXT NOT NULL,
    classified_intent TEXT NOT NULL DEFAULT 'general_update',
    urgency TEXT NOT NULL DEFAULT 'normal' CHECK (urgency IN ('low', 'normal', 'high', 'critical')),
    routed_work_node_id TEXT REFERENCES work_nodes(id) ON DELETE SET NULL,
    stream_event_id TEXT REFERENCES stream_events(id) ON DELETE SET NULL,
    routing_confidence DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    routing_rationale TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'routed' CHECK (status IN ('routed', 'replied', 'archived', 'logged_local', 'sent_smtp', 'smtp_error')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_bridge_messages_node ON external_bridge_messages(routed_work_node_id, created_at DESC);

CREATE TABLE IF NOT EXISTS workspace_invites (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    token TEXT NOT NULL UNIQUE, -- SHA-256 of the link
    email TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'member',
    clearance_level INTEGER NOT NULL DEFAULT 2,
    scopes JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_by_id TEXT REFERENCES participants(id) ON DELETE SET NULL,
    accepted_by_id TEXT REFERENCES participants(id) ON DELETE SET NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS refresh_sessions (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    participant_id TEXT NOT NULL REFERENCES participants(id) ON DELETE CASCADE,
    token_hash TEXT NOT NULL UNIQUE,
    expires_at TIMESTAMPTZ NOT NULL,
    revoked_at TIMESTAMPTZ,
    replaced_by_id TEXT,
    ip_address TEXT NOT NULL DEFAULT '',
    user_agent TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_refresh_sessions_participant ON refresh_sessions(participant_id, revoked_at);

CREATE TABLE IF NOT EXISTS agent_api_keys (
    id VARCHAR(64) PRIMARY KEY,
    workspace_id VARCHAR(64) NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    participant_id VARCHAR(64) NOT NULL REFERENCES participants(id) ON DELETE CASCADE,
    owner_participant_id VARCHAR(64) REFERENCES participants(id) ON DELETE SET NULL,
    client_type VARCHAR(32) NOT NULL DEFAULT 'custom',
    device_label VARCHAR(120) NOT NULL DEFAULT '',
    key_prefix VARCHAR(32) NOT NULL,
    key_hash VARCHAR(128) NOT NULL UNIQUE,
    scopes JSONB NOT NULL DEFAULT '[]'::jsonb,
    clearance_level INTEGER NOT NULL DEFAULT 2,
    last_used_at TIMESTAMPTZ,
    last_client_ip VARCHAR(64) NOT NULL DEFAULT '',
    last_user_agent VARCHAR(256) NOT NULL DEFAULT '',
    expires_at TIMESTAMPTZ,
    revoked_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_agent_api_keys_workspace ON agent_api_keys(workspace_id, revoked_at);
CREATE INDEX IF NOT EXISTS idx_agent_api_keys_participant ON agent_api_keys(participant_id);
CREATE INDEX IF NOT EXISTS idx_agent_api_keys_owner ON agent_api_keys(owner_participant_id);

CREATE TABLE IF NOT EXISTS attachments (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    work_node_id TEXT NOT NULL REFERENCES work_nodes(id) ON DELETE CASCADE,
    stream_event_id TEXT REFERENCES stream_events(id) ON DELETE SET NULL,
    uploaded_by_id TEXT REFERENCES participants(id) ON DELETE SET NULL,
    filename TEXT NOT NULL,
    content_type TEXT NOT NULL DEFAULT 'application/octet-stream',
    size_bytes INTEGER NOT NULL DEFAULT 0,
    storage_path TEXT NOT NULL,
    extracted_text TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS chat_channels (
    id VARCHAR(64) PRIMARY KEY,
    workspace_id VARCHAR(64) NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    kind VARCHAR(24) NOT NULL DEFAULT 'public',
    name VARCHAR(140) NOT NULL DEFAULT '',
    topic VARCHAR(300) NOT NULL DEFAULT '',
    dm_key VARCHAR(160),
    linked_work_node_id VARCHAR(64) REFERENCES work_nodes(id) ON DELETE SET NULL,
    created_by_id VARCHAR(64) REFERENCES participants(id) ON DELETE SET NULL,
    is_archived BOOLEAN NOT NULL DEFAULT FALSE,
    last_message_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_chat_channels_workspace ON chat_channels(workspace_id, last_message_at);
CREATE INDEX IF NOT EXISTS idx_chat_channels_dm_key ON chat_channels(dm_key);

CREATE TABLE IF NOT EXISTS chat_channel_members (
    id VARCHAR(64) PRIMARY KEY,
    channel_id VARCHAR(64) NOT NULL REFERENCES chat_channels(id) ON DELETE CASCADE,
    participant_id VARCHAR(64) NOT NULL REFERENCES participants(id) ON DELETE CASCADE,
    role VARCHAR(24) NOT NULL DEFAULT 'member',
    last_read_at TIMESTAMPTZ,
    muted BOOLEAN NOT NULL DEFAULT FALSE,
    joined_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE(channel_id, participant_id)
);
CREATE INDEX IF NOT EXISTS idx_chat_channel_members_participant ON chat_channel_members(participant_id);

-- Per-participant "last looked at this WorkNode" marker for catch-up briefs
CREATE TABLE IF NOT EXISTS node_views (
    id VARCHAR(64) PRIMARY KEY,
    workspace_id VARCHAR(64) NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    work_node_id VARCHAR(64) NOT NULL REFERENCES work_nodes(id) ON DELETE CASCADE,
    participant_id VARCHAR(64) NOT NULL REFERENCES participants(id) ON DELETE CASCADE,
    last_viewed_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE(work_node_id, participant_id)
);
CREATE INDEX IF NOT EXISTS idx_node_views_participant ON node_views(participant_id);

CREATE TABLE IF NOT EXISTS chat_messages (
    id VARCHAR(64) PRIMARY KEY,
    workspace_id VARCHAR(64) NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    channel_id VARCHAR(64) NOT NULL REFERENCES chat_channels(id) ON DELETE CASCADE,
    author_id VARCHAR(64) REFERENCES participants(id) ON DELETE SET NULL,
    parent_message_id VARCHAR(64) REFERENCES chat_messages(id) ON DELETE SET NULL,
    body TEXT NOT NULL DEFAULT '',
    message_type VARCHAR(32) NOT NULL DEFAULT 'text',
    reactions JSONB NOT NULL DEFAULT '{}'::jsonb,
    metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    edited_at TIMESTAMPTZ,
    deleted_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_chat_messages_channel_created ON chat_messages(channel_id, created_at);

CREATE TABLE IF NOT EXISTS scheduled_meetings (
    id VARCHAR(64) PRIMARY KEY,
    workspace_id VARCHAR(64) NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    work_node_id VARCHAR(64) REFERENCES work_nodes(id) ON DELETE SET NULL,
    chat_channel_id VARCHAR(64) REFERENCES chat_channels(id) ON DELETE SET NULL,
    live_room_id VARCHAR(64) REFERENCES live_room_sessions(id) ON DELETE SET NULL,
    organizer_id VARCHAR(64) REFERENCES participants(id) ON DELETE SET NULL,
    title VARCHAR(240) NOT NULL,
    agenda TEXT NOT NULL DEFAULT '',
    starts_at TIMESTAMPTZ NOT NULL,
    ends_at TIMESTAMPTZ NOT NULL,
    timezone VARCHAR(64) NOT NULL DEFAULT 'UTC',
    recurrence_rule VARCHAR(32) NOT NULL DEFAULT 'none',
    status VARCHAR(24) NOT NULL DEFAULT 'scheduled',
    attendees JSONB NOT NULL DEFAULT '[]'::jsonb,
    external_emails JSONB NOT NULL DEFAULT '[]'::jsonb,
    auto_record_summary BOOLEAN NOT NULL DEFAULT TRUE,
    invites_sent BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_scheduled_meetings_workspace_starts ON scheduled_meetings(workspace_id, starts_at);

-- ---------------------------------------------------------------------------
-- 8. Zero-Trust PostgreSQL Row-Level Security (RLS)
--    Session context expects:
--      SET LOCAL app.current_actor_id = 'user-maya';
--      SET LOCAL app.current_actor_clearance = '4';
--      SET LOCAL app.current_actor_role = 'admin';
--      SET LOCAL app.current_actor_scopes = '["engineering","executive"]';
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION fn_actor_can_access_policy(policy JSONB)
RETURNS BOOLEAN
LANGUAGE plpgsql
STABLE
AS $$
DECLARE
    actor_id TEXT := current_setting('app.current_actor_id', true);
    actor_clearance INTEGER := COALESCE(NULLIF(current_setting('app.current_actor_clearance', true), '')::INTEGER, 1);
    actor_role TEXT := COALESCE(current_setting('app.current_actor_role', true), 'contractor');
    actor_scopes JSONB := COALESCE(NULLIF(current_setting('app.current_actor_scopes', true), '')::JSONB, '[]'::jsonb);
    min_clearance INTEGER := COALESCE((policy->>'min_clearance')::INTEGER, 1);
    allowed_roles JSONB := COALESCE(policy->'allowed_roles', '[]'::jsonb);
    required_scopes JSONB := COALESCE(policy->'required_scopes', '[]'::jsonb);
    explicit_allow JSONB := COALESCE(policy->'explicit_allow_ids', '[]'::jsonb);
    explicit_deny JSONB := COALESCE(policy->'explicit_deny_ids', '[]'::jsonb);
    req_scope TEXT;
BEGIN
    IF actor_id IS NULL OR actor_id = '' THEN
        RETURN TRUE;
    END IF;
    IF explicit_deny ? actor_id THEN
        RETURN FALSE;
    END IF;
    IF explicit_allow ? actor_id THEN
        RETURN TRUE;
    END IF;
    IF actor_clearance < min_clearance THEN
        RETURN FALSE;
    END IF;
    IF jsonb_array_length(allowed_roles) > 0 AND NOT (allowed_roles ? actor_role) THEN
        RETURN FALSE;
    END IF;
    FOR req_scope IN SELECT jsonb_array_elements_text(required_scopes) LOOP
        IF NOT (actor_scopes ? req_scope) THEN
            RETURN FALSE;
        END IF;
    END LOOP;
    RETURN TRUE;
END;
$$;

ALTER TABLE work_nodes ENABLE ROW LEVEL SECURITY;
ALTER TABLE stream_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE execution_tasks ENABLE ROW LEVEL SECURITY;
ALTER TABLE live_room_sessions ENABLE ROW LEVEL SECURITY;
ALTER TABLE state_mutation_logs ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS rls_work_nodes_policy ON work_nodes;
CREATE POLICY rls_work_nodes_policy ON work_nodes
    USING (fn_actor_can_access_policy(access_policy));

DROP POLICY IF EXISTS rls_stream_events_policy ON stream_events;
CREATE POLICY rls_stream_events_policy ON stream_events
    USING (
        EXISTS (
            SELECT 1 FROM work_nodes wn
            WHERE wn.id = stream_events.work_node_id
              AND fn_actor_can_access_policy(wn.access_policy)
        )
    );

DROP POLICY IF EXISTS rls_execution_tasks_policy ON execution_tasks;
CREATE POLICY rls_execution_tasks_policy ON execution_tasks
    USING (
        EXISTS (
            SELECT 1 FROM work_nodes wn
            WHERE wn.id = execution_tasks.work_node_id
              AND fn_actor_can_access_policy(wn.access_policy)
        )
    );

DROP POLICY IF EXISTS rls_live_rooms_policy ON live_room_sessions;
CREATE POLICY rls_live_rooms_policy ON live_room_sessions
    USING (
        EXISTS (
            SELECT 1 FROM work_nodes wn
            WHERE wn.id = live_room_sessions.work_node_id
              AND fn_actor_can_access_policy(wn.access_policy)
        )
    );

DROP POLICY IF EXISTS rls_state_mutations_policy ON state_mutation_logs;
CREATE POLICY rls_state_mutations_policy ON state_mutation_logs
    USING (
        EXISTS (
            SELECT 1 FROM work_nodes wn
            WHERE wn.id = state_mutation_logs.work_node_id
              AND fn_actor_can_access_policy(wn.access_policy)
        )
    );

-- Check foreign keys at commit: the ORM may insert a child row before its parent (migration 0005).
DO $$
DECLARE fk record;
BEGIN
    FOR fk IN
        SELECT conrelid::regclass AS tbl, conname
        FROM pg_constraint
        WHERE contype = 'f' AND connamespace = current_schema()::regnamespace
    LOOP
        EXECUTE format('ALTER TABLE %s ALTER CONSTRAINT %I DEFERRABLE INITIALLY DEFERRED', fk.tbl, fk.conname);
    END LOOP;
END $$;
