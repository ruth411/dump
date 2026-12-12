"""Photo jobs owed are saved with the change they belong to (TASK-87)."""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """A photo still processing is owed a job; files to delete are kept as rows."""
    op.add_column(
        "photos", sa.Column("queued_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.create_table(
        "storage_cleanups",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("keys", postgresql.ARRAY(sa.Text()), nullable=False),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_storage_cleanups"),
    )
    op.create_index(
        "ix_storage_cleanups_due_at", "storage_cleanups", ["due_at"], unique=False
    )


def downgrade() -> None:
    """Correct schema through a new forward revision."""
    raise RuntimeError("Migrations are forward-only")
