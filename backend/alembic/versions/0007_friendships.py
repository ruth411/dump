"""Add friend requests and friendships (TASK-61)."""

import sqlalchemy as sa

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "friendships",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("requester_id", sa.Uuid(), nullable=False),
        sa.Column("addressee_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "requester_id <> addressee_id", name=op.f("ck_friendships_not_self")
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'accepted')", name=op.f("ck_friendships_status")
        ),
        sa.CheckConstraint(
            "(status = 'accepted') = (accepted_at IS NOT NULL)",
            name=op.f("ck_friendships_accepted_at"),
        ),
        sa.ForeignKeyConstraint(
            ["requester_id"], ["users.id"], name="fk_friendships_requester_id_users"
        ),
        sa.ForeignKeyConstraint(
            ["addressee_id"], ["users.id"], name="fk_friendships_addressee_id_users"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_friendships"),
    )
    op.create_index("ix_friendships_requester_id", "friendships", ["requester_id"])
    op.create_index("ix_friendships_addressee_id", "friendships", ["addressee_id"])
    # One row per pair of people, whichever of them asked.
    op.create_index(
        "uq_friendships_pair",
        "friendships",
        [
            sa.text("least(requester_id, addressee_id)"),
            sa.text("greatest(requester_id, addressee_id)"),
        ],
        unique=True,
    )


def downgrade() -> None:
    """Correct schema through a new forward revision."""
    raise RuntimeError("Migrations are forward-only")
