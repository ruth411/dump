"""Create the initial Dump schema and enable pgvector."""

import sqlalchemy as sa
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create tables before adding the three cyclic foreign keys."""
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.create_table(
        "users",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("email", sa.String(320), nullable=False),
        sa.Column("display_name", sa.String(255), nullable=False),
        sa.Column("avatar_url", sa.String(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_users"),
    )
    op.create_index(
        "uq_users_email_lower", "users", [sa.text("lower(email)")], unique=True
    )
    op.create_table(
        "trips",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("description", sa.String(), nullable=True),
        sa.Column("cover_photo_id", sa.Uuid(), nullable=True),
        sa.Column("date_start", sa.Date(), nullable=False),
        sa.Column("date_end", sa.Date(), nullable=False),
        sa.Column("invite_code", sa.String(8), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint("date_end >= date_start", name=op.f("ck_trips_date_range")),
        sa.CheckConstraint(
            "invite_code ~ '^[A-Za-z0-9]{8}$'", name=op.f("ck_trips_invite_code_format")
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name="fk_trips_created_by_users"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_trips"),
    )
    op.create_index("ix_trips_created_by", "trips", ["created_by"])
    op.create_index(
        "uq_trips_invite_code_lower",
        "trips",
        [sa.text("lower(invite_code)")],
        unique=True,
    )
    op.create_table(
        "trip_members",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("trip_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column(
            "role",
            sa.Enum(
                "owner",
                "member",
                name="member_role",
                native_enum=False,
                create_constraint=True,
            ),
            server_default="member",
            nullable=False,
        ),
        sa.Column(
            "joined_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["trip_id"], ["trips.id"], name="fk_trip_members_trip_id_trips"
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name="fk_trip_members_user_id_users"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_trip_members"),
        sa.UniqueConstraint(
            "trip_id", "user_id", name="uq_trip_members_trip_id_user_id"
        ),
    )
    op.create_index("ix_trip_members_user_id", "trip_members", ["user_id"])
    op.create_table(
        "duplicate_groups",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("trip_id", sa.Uuid(), nullable=False),
        sa.Column("best_photo_id", sa.Uuid(), nullable=True),
        sa.Column(
            "photo_count", sa.Integer(), server_default=sa.text("0"), nullable=False
        ),
        sa.CheckConstraint(
            "photo_count >= 0", name=op.f("ck_duplicate_groups_photo_count")
        ),
        sa.ForeignKeyConstraint(
            ["trip_id"], ["trips.id"], name="fk_duplicate_groups_trip_id_trips"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_duplicate_groups"),
    )
    op.create_index("ix_duplicate_groups_trip_id", "duplicate_groups", ["trip_id"])
    op.create_table(
        "photos",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("trip_id", sa.Uuid(), nullable=False),
        sa.Column("uploaded_by", sa.Uuid(), nullable=False),
        sa.Column("s3_key", sa.String(), nullable=False),
        sa.Column("thumbnail_s3_key", sa.String(), nullable=False),
        sa.Column("phash", sa.String(16), nullable=False),
        sa.Column("dhash", sa.String(16), nullable=False),
        sa.Column("duplicate_group_id", sa.Uuid(), nullable=True),
        sa.Column("width", sa.Integer(), nullable=False),
        sa.Column("height", sa.Integer(), nullable=False),
        sa.Column("file_size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("taken_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("latitude", sa.Float(), nullable=True),
        sa.Column("longitude", sa.Float(), nullable=True),
        sa.Column("camera_model", sa.String(), nullable=True),
        sa.Column(
            "uploaded_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "width > 0 AND height > 0", name=op.f("ck_photos_dimensions")
        ),
        sa.CheckConstraint("file_size_bytes > 0", name=op.f("ck_photos_file_size")),
        sa.CheckConstraint(
            "latitude BETWEEN -90 AND 90", name=op.f("ck_photos_latitude")
        ),
        sa.CheckConstraint(
            "longitude BETWEEN -180 AND 180", name=op.f("ck_photos_longitude")
        ),
        sa.ForeignKeyConstraint(
            ["trip_id"], ["trips.id"], name="fk_photos_trip_id_trips"
        ),
        sa.ForeignKeyConstraint(
            ["uploaded_by"], ["users.id"], name="fk_photos_uploaded_by_users"
        ),
        sa.ForeignKeyConstraint(
            ["duplicate_group_id"],
            ["duplicate_groups.id"],
            name="fk_photos_duplicate_group_id_duplicate_groups",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_photos"),
    )
    for column in ("trip_id", "uploaded_by", "duplicate_group_id"):
        op.create_index(f"ix_photos_{column}", "photos", [column])
    op.create_table(
        "face_clusters",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("trip_id", sa.Uuid(), nullable=False),
        sa.Column("representative_face_id", sa.Uuid(), nullable=False),
        sa.Column("claimed_by", sa.Uuid(), nullable=True),
        sa.Column(
            "face_count", sa.Integer(), server_default=sa.text("0"), nullable=False
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint("face_count >= 0", name=op.f("ck_face_clusters_face_count")),
        sa.ForeignKeyConstraint(
            ["trip_id"], ["trips.id"], name="fk_face_clusters_trip_id_trips"
        ),
        sa.ForeignKeyConstraint(
            ["claimed_by"], ["users.id"], name="fk_face_clusters_claimed_by_users"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_face_clusters"),
    )
    for column in ("trip_id", "claimed_by"):
        op.create_index(f"ix_face_clusters_{column}", "face_clusters", [column])
    op.create_table(
        "face_detections",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("photo_id", sa.Uuid(), nullable=False),
        sa.Column("bounding_box", postgresql.JSONB(), nullable=False),
        sa.Column("embedding", Vector(512), nullable=False),
        sa.Column("cluster_id", sa.Uuid(), nullable=True),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.CheckConstraint(
            "confidence BETWEEN 0 AND 1", name=op.f("ck_face_detections_confidence")
        ),
        sa.CheckConstraint(
            "CASE WHEN jsonb_typeof(bounding_box) = 'object' AND "
            "bounding_box ?& ARRAY['x', 'y', 'w', 'h'] AND "
            "jsonb_typeof(bounding_box->'x') = 'number' AND "
            "jsonb_typeof(bounding_box->'y') = 'number' AND "
            "jsonb_typeof(bounding_box->'w') = 'number' AND "
            "jsonb_typeof(bounding_box->'h') = 'number' "
            # CASE guarantees the casts only run after every type guard passed.
            "THEN (bounding_box->>'x')::float BETWEEN 0 AND 1 AND "
            "(bounding_box->>'y')::float BETWEEN 0 AND 1 AND "
            "(bounding_box->>'w')::float > 0 AND "
            "(bounding_box->>'h')::float > 0 AND "
            "(bounding_box->>'x')::float + (bounding_box->>'w')::float <= 1 AND "
            "(bounding_box->>'y')::float + (bounding_box->>'h')::float <= 1 "
            "ELSE false END",
            name=op.f("ck_face_detections_bounding_box"),
        ),
        sa.ForeignKeyConstraint(
            ["photo_id"], ["photos.id"], name="fk_face_detections_photo_id_photos"
        ),
        sa.ForeignKeyConstraint(
            ["cluster_id"],
            ["face_clusters.id"],
            name="fk_face_detections_cluster_id_face_clusters",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_face_detections"),
    )
    for column in ("photo_id", "cluster_id"):
        op.create_index(f"ix_face_detections_{column}", "face_detections", [column])
    op.create_foreign_key(
        "fk_trips_cover_photo_id_photos", "trips", "photos", ["cover_photo_id"], ["id"]
    )
    op.create_foreign_key(
        "fk_duplicate_groups_best_photo_id_photos",
        "duplicate_groups",
        "photos",
        ["best_photo_id"],
        ["id"],
    )
    op.create_foreign_key(
        "fk_face_clusters_representative_face_id_face_detections",
        "face_clusters",
        "face_detections",
        ["representative_face_id"],
        ["id"],
    )


def downgrade() -> None:
    """Avoid destructive rollback; correct schema through a new revision."""
    raise RuntimeError("Migrations are forward-only")
