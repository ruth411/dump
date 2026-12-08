"""Request-scoped async SQLAlchemy sessions."""

from collections.abc import AsyncIterator

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    """Yield a session; callers explicitly commit successful writes."""
    async with request.app.state.session_factory() as session:
        yield session
