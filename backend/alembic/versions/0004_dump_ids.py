"""Add Dump IDs, the handle people use to find each other (TASK-60)."""

import sqlalchemy as sa

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

# Copied from app.models.entities.DUMP_ID_PATTERN so this revision never changes.
DUMP_ID_PATTERN = r"^[a-z][a-z0-9_.]{2,19}$"


def upgrade() -> None:
    """Existing users keep their rows; dump_id stays NULL until they choose one."""
    op.add_column("users", sa.Column("dump_id", sa.String(20), nullable=True))
    op.create_unique_constraint("uq_users_dump_id", "users", ["dump_id"])
    op.create_check_constraint(
        op.f("ck_users_dump_id_format"), "users", f"dump_id ~ '{DUMP_ID_PATTERN}'"
    )


def downgrade() -> None:
    """Correct schema through a new forward revision."""
    raise RuntimeError("Migrations are forward-only")
