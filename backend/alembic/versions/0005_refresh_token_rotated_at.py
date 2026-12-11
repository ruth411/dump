"""Record when a refresh token was rotated, for the retry grace (TASK-72)."""

import sqlalchemy as sa

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Existing revoked rows get NULL, so they keep the strict reuse rule."""
    op.add_column(
        "refresh_tokens",
        sa.Column("rotated_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    """Correct schema through a new forward revision."""
    raise RuntimeError("Migrations are forward-only")
