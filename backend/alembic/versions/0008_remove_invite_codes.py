"""Remove invite codes: owners add friends to albums instead (TASK-62)."""

from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Trips and memberships are kept; only the invite code goes."""
    op.drop_index("uq_trips_invite_code_lower", table_name="trips")
    op.drop_constraint(op.f("ck_trips_invite_code_format"), "trips", type_="check")
    op.drop_column("trips", "invite_code")


def downgrade() -> None:
    """Correct schema through a new forward revision."""
    raise RuntimeError("Migrations are forward-only")
