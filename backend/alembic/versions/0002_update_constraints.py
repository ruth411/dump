"""Apply constraint fixes to existing and newly created databases."""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Preserve rows and support either previously published 0001 variant."""
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM pg_constraint
                WHERE conrelid = 'trip_members'::regclass
                  AND conname = 'uq_trip_members_trip_id'
            ) THEN
                ALTER TABLE trip_members
                    RENAME CONSTRAINT uq_trip_members_trip_id
                    TO uq_trip_members_trip_id_user_id;
            END IF;
        END $$
    """)
    op.drop_constraint(
        op.f("ck_face_detections_bounding_box"), "face_detections", type_="check"
    )
    op.create_check_constraint(
        op.f("ck_face_detections_bounding_box"),
        "face_detections",
        "CASE WHEN jsonb_typeof(bounding_box) = 'object' AND "
        "bounding_box ?& ARRAY['x', 'y', 'w', 'h'] AND "
        "jsonb_typeof(bounding_box->'x') = 'number' AND "
        "jsonb_typeof(bounding_box->'y') = 'number' AND "
        "jsonb_typeof(bounding_box->'w') = 'number' AND "
        "jsonb_typeof(bounding_box->'h') = 'number' "
        "THEN (bounding_box->>'x')::float BETWEEN 0 AND 1 AND "
        "(bounding_box->>'y')::float BETWEEN 0 AND 1 AND "
        "(bounding_box->>'w')::float > 0 AND "
        "(bounding_box->>'h')::float > 0 AND "
        "(bounding_box->>'x')::float + (bounding_box->>'w')::float <= 1 AND "
        "(bounding_box->>'y')::float + (bounding_box->>'h')::float <= 1 "
        "ELSE false END",
    )


def downgrade() -> None:
    """Correct schema through a new forward revision."""
    raise RuntimeError("Migrations are forward-only")
