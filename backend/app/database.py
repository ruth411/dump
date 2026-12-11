"""Request-scoped async SQLAlchemy sessions."""

from collections.abc import AsyncIterator

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    """Yield a session; callers explicitly commit successful writes."""
    factory = getattr(request.app.state, "session_factory", None)
    if factory is None:
        # TASK-67: the factory is made at startup; say so instead of AttributeError.
        raise RuntimeError(
            "No database session factory: the app's lifespan has not run. "
            "In tests, wrap the client in "
            "`async with app.router.lifespan_context(app)`."
        )
    async with factory() as session:
        yield session
