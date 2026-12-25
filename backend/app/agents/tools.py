from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class ToolDefinition:
    name: str
    description: str
    parameters: dict[str, Any]


@dataclass
class ToolCall:
    tool_name: str
    arguments: dict[str, Any]


@dataclass
class AgentResult:
    agent_id: str
    summary: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    used_llm: bool = False
    raw_output: dict[str, Any] = field(default_factory=dict)


@dataclass
class MCPToolDescriptor:
    id: str
    server: str
    name: str
    description: str
    status: str  # connected | standby
    risk_level: str
    scopes_required: list[str]


CORE_AGENT_TOOLS: list[ToolDefinition] = [
    ToolDefinition(
        name="propose_spec_mutation",
        description="Propose a structured markdown patch to a WorkNode's living_spec and refresh its state_summary.",
        parameters={
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "rationale": {"type": "string"},
                "section_heading": {"type": "string"},
                "addition_lines": {"type": "array", "items": {"type": "string"}},
                "replacements": {"type": "array", "items": {"type": "array", "items": {"type": "string"}}},
                "proposed_living_spec": {"type": "string"},
                "updated_summary": {"type": "string"},
            },
            "required": ["title", "rationale", "section_heading", "addition_lines"],
        },
    ),
    ToolDefinition(
        name="propose_execution_tasks",
        description="Derive concrete ExecutionTasks assigned to humans or worker agents and flag high-risk approvals.",
        parameters={
            "type": "object",
            "properties": {
                "tasks": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "title": {"type": "string"},
                            "description": {"type": "string"},
                            "assignee_id": {"type": "string"},
                            "priority": {"type": "string", "enum": ["p0", "p1", "p2", "p3"]},
                            "risk_level": {"type": "string"},
                            "approval_required": {"type": "boolean"},
                        },
                        "required": ["title", "assignee_id", "risk_level", "approval_required"],
                    },
                }
            },
            "required": ["tasks"],
        },
    ),
    ToolDefinition(
        name="answer_with_provenance",
        description="Answer a query strictly from RBAC-authorized WorkNodes citing exact mutation and stream IDs.",
        parameters={
            "type": "object",
            "properties": {
                "answer": {"type": "string"},
                "cited_node_ids": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["answer"],
        },
    ),
    ToolDefinition(
        name="route_external_message",
        description="Classify an external email/webhook and route it to the highest-signal WorkNode.",
        parameters={
            "type": "object",
            "properties": {
                "target_node_id": {"type": "string"},
                "classified_intent": {"type": "string"},
                "urgency": {"type": "string"},
                "executive_summary": {"type": "string"},
            },
            "required": ["target_node_id", "classified_intent", "urgency", "executive_summary"],
        },
    ),
    ToolDefinition(
        name="append_canvas_decision",
        description="Write a structured decision, spec patch, or action item to a LiveRoomSession shared canvas.",
        parameters={
            "type": "object",
            "properties": {
                "kind": {"type": "string"},
                "text": {"type": "string"},
            },
            "required": ["kind", "text"],
        },
    ),
    ToolDefinition(
        name="summarize_meeting",
        description=(
            "Summarize a meeting transcript: a short summary, the decisions made, concrete action items, "
            "and markdown bullet lines to add to the WorkNode's Living Spec (empty if nothing spec-worthy)."
        ),
        parameters={
            "type": "object",
            "properties": {
                "summary": {"type": "string"},
                "decisions": {"type": "array", "items": {"type": "string"}},
                "action_items": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "title": {"type": "string"},
                            "assignee_id": {"type": "string"},
                            "risk_level": {"type": "string", "enum": ["low", "medium", "high"]},
                            "approval_required": {"type": "boolean"},
                        },
                        "required": ["title"],
                    },
                },
                "spec_addition_lines": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["summary", "decisions", "action_items", "spec_addition_lines"],
        },
    ),
]


MCP_TOOL_REGISTRY: list[MCPToolDescriptor] = [
    MCPToolDescriptor(
        id="mcp-github-pr",
        server="github-mcp",
        name="github.create_pr",
        description="Open pull requests and attach WorkNode provenance links for @atlas code changes.",
        status="connected",
        risk_level="medium",
        scopes_required=["engineering"],
    ),
    MCPToolDescriptor(
        id="mcp-smtp-bridge",
        server="email-bridge-mcp",
        name="smtp.send_bridge_email",
        description="Dispatch approved outbound emails anchored to a WorkNode StreamEvent.",
        status="connected",
        risk_level="medium",
        scopes_required=["external_comms"],
    ),
    MCPToolDescriptor(
        id="mcp-pagerduty-ack",
        server="pagerduty-mcp",
        name="pagerduty.ack_incident",
        description="Acknowledge and sync P0 incident responder state with DecisionContext incident nodes.",
        status="connected",
        risk_level="high",
        scopes_required=["engineering", "security"],
    ),
    MCPToolDescriptor(
        id="mcp-linear-sync",
        server="linear-migration-mcp",
        name="linear.import_legacy",
        description="One-way ingestion bridge for legacy Jira/Linear issues into unified WorkNodes.",
        status="standby",
        risk_level="low",
        scopes_required=["product"],
    ),
    MCPToolDescriptor(
        id="mcp-1ctx-overview",
        server="decisioncontext-mcp",
        name="get_workspace_overview",
        description="Inspect workspace metadata, agent clearance, accessible node count, and open Focus Feed items.",
        status="connected",
        risk_level="low",
        scopes_required=["read"],
    ),
    MCPToolDescriptor(
        id="mcp-1ctx-list-nodes",
        server="decisioncontext-mcp",
        name="list_accessible_nodes",
        description="List WorkNodes accessible under Zero-Trust RBAC and clearance constraints.",
        status="connected",
        risk_level="low",
        scopes_required=["read"],
    ),
    MCPToolDescriptor(
        id="mcp-1ctx-get-node",
        server="decisioncontext-mcp",
        name="get_node_context",
        description="Retrieve Living Spec, compressed state_summary, tasks, and recent stream events for a WorkNode.",
        status="connected",
        risk_level="low",
        scopes_required=["read"],
    ),
    MCPToolDescriptor(
        id="mcp-1ctx-search-graph",
        server="decisioncontext-mcp",
        name="search_work_graph",
        description="Zero-Trust provenance-backed semantic & keyword retrieval across accessible WorkNodes.",
        status="connected",
        risk_level="low",
        scopes_required=["read"],
    ),
    MCPToolDescriptor(
        id="mcp-1ctx-post-stream",
        server="decisioncontext-mcp",
        name="post_node_stream_event",
        description="Post a contextual update, decision, or agent note into a WorkNode stream.",
        status="connected",
        risk_level="low",
        scopes_required=["write"],
    ),
    MCPToolDescriptor(
        id="mcp-1ctx-create-task",
        server="decisioncontext-mcp",
        name="create_execution_task",
        description="Create an ExecutionTask anchored to a WorkNode (high-risk tasks enter human approval).",
        status="connected",
        risk_level="medium",
        scopes_required=["write"],
    ),
    MCPToolDescriptor(
        id="mcp-1ctx-update-task",
        server="decisioncontext-mcp",
        name="update_execution_task",
        description="Update an ExecutionTask's status or details without bypassing human approval gates.",
        status="connected",
        risk_level="medium",
        scopes_required=["write"],
    ),
    MCPToolDescriptor(
        id="mcp-1ctx-propose-spec",
        server="decisioncontext-mcp",
        name="propose_spec_update",
        description="Queue an approval-gated Living Spec diff proposal in Focus Feed for human review.",
        status="connected",
        risk_level="medium",
        scopes_required=["propose"],
    ),
]
