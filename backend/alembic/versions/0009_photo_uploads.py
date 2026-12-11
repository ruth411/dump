"""Photos are uploaded first and processed afterwards (TASK-6)."""

import sqlalchemy as sa

from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Fingerprints and thumbnails wait for processing; uploads can be retried."""
    for column in ("thumbnail_s3_key", "phash", "dhash"):
        op.alter_column("photos", column, nullable=True)
    # Photos from before this were complete, so they start out ready.
    op.add_column(
        "photos",
        sa.Column("status", sa.String(16), nullable=False, server_default="ready"),
    )
    op.alter_column("photos", "status", server_default=sa.text("'processing'"))
    op.add_column("photos", sa.Column("content_sha256", sa.String(64)))
    op.create_check_constraint(
        op.f("ck_photos_status"),
        "photos",
        "status IN ('processing', 'ready', 'failed')",
    )
    op.create_check_constraint(
        op.f("ck_photos_ready_is_processed"),
        "photos",
        "status <> 'ready' OR (phash IS NOT NULL AND dhash IS NOT NULL "
        "AND thumbnail_s3_key IS NOT NULL)",
    )
    op.create_unique_constraint(
        "uq_photos_trip_id_uploaded_by_content_sha256",
        "photos",
        ["trip_id", "uploaded_by", "content_sha256"],
    )


def downgrade() -> None:
    """Correct schema through a new forward revision."""
    raise RuntimeError("Migrations are forward-only")
