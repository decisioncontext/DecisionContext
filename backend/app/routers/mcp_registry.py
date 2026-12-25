from __future__ import annotations

from dataclasses import asdict
from fastapi import APIRouter, Depends

from app.agents.tools import MCP_TOOL_REGISTRY
from app.models import Participant
from app.routers.helpers import get_current_actor

router = APIRouter(prefix="/api/mcp", tags=["mcp"])


@router.get("/tools")
async def list_mcp_tools(_actor: Participant = Depends(get_current_actor)):
    return {"tools": [asdict(t) for t in MCP_TOOL_REGISTRY]}
