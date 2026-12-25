"""Print a password reset link, for when no admin can sign in and email is not set up.

Usage, on the server:  python -m app.reset_password person@company.com
"""
from __future__ import annotations

import asyncio
import sys

from sqlalchemy import select

from app.config import get_settings
from app.core.auth import create_password_reset_token
from app.database import AsyncSessionLocal
from app.models import Participant


async def reset_link(email: str) -> str | None:
    async with AsyncSessionLocal() as db:
        res = await db.execute(
            select(Participant).where(
                Participant.email == email.strip().lower(),
                Participant.kind == "human",
                Participant.is_active.is_(True),
            )
        )
        user = res.scalars().first()
    if user is None:
        return None
    base = get_settings().public_base_url.strip().rstrip("/") or "http://localhost:3001"
    return f"{base}/?reset={create_password_reset_token(user.id, user.password_hash)}"


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    link = asyncio.run(reset_link(sys.argv[1]))
    if link is None:
        sys.exit("No active person has that email address.")
    print(f"This link works once, within 24 hours:\n{link}")
