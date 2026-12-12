"""Relational mapping of the seven entities in dump.md section 7."""

from datetime import date, datetime
from typing import Any
from uuid import UUID, uuid4

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    MetaData,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

# TASK-60: 3-20 characters, lowercase ASCII letters, digits, "_" and "."; starts
# with a letter. Stored lowercase, so plain uniqueness is unique ignoring case.
DUMP_ID_PATTERN = r"^[a-z][a-z0-9_.]{2,19}$"


class Base(DeclarativeBase):
    """Shared metadata with deterministic names for future migrations."""

    metadata = MetaData(
        naming_convention={
            "ix": "ix_%(table_name)s_%(column_0_name)s",
            "uq": "uq_%(table_name)s_%(column_0_N_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
            "pk": "pk_%(table_name)s",
        }
    )


class User(Base):
    """Account profile; people sign in with Apple only (TASK-3)."""

    __tablename__ = "users"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    # Apple's stable user ID (identity token "sub"). Nullable only so the
    # migration accepts rows created before sign-in existed.
    apple_sub: Mapped[str | None] = mapped_column(String(255), unique=True)
    # Apple may not share an email, and it may be a private relay address.
    email: Mapped[str | None] = mapped_column(String(320))
    display_name: Mapped[str] = mapped_column(String(255))
    avatar_url: Mapped[str | None]
    # How other people find and add this person; NULL until they choose one.
    dump_id: Mapped[str | None] = mapped_column(String(20), unique=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    claimed_clusters: Mapped[list["FaceCluster"]] = relationship(lazy="raise")

    __table_args__ = (
        Index("uq_users_email_lower", func.lower(email), unique=True),
        CheckConstraint(f"dump_id ~ '{DUMP_ID_PATTERN}'", name="dump_id_format"),
    )

    @property
    def face_cluster_ids(self) -> list[UUID]:
        """Return claim IDs after explicitly loading claimed_clusters."""
        return [cluster.id for cluster in self.claimed_clusters]


class Friendship(Base):
    """A friend request, then a friendship once accepted (TASK-61).

    One row per pair of people, whoever asked first. Declining or cancelling
    deletes the row, so the request can be sent again later.
    """

    __tablename__ = "friendships"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    requester_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), index=True)
    addressee_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), index=True)
    status: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    requester: Mapped[User] = relationship(foreign_keys=[requester_id], lazy="raise")
    addressee: Mapped[User] = relationship(foreign_keys=[addressee_id], lazy="raise")

    __table_args__ = (
        CheckConstraint("requester_id <> addressee_id", name="not_self"),
        CheckConstraint("status IN ('pending', 'accepted')", name="status"),
        CheckConstraint(
            "(status = 'accepted') = (accepted_at IS NOT NULL)", name="accepted_at"
        ),
        Index(
            "uq_friendships_pair",
            func.least(requester_id, addressee_id),
            func.greatest(requester_id, addressee_id),
            unique=True,
        ),
    )


class SignInNonce(Base):
    """A server-issued Sign in with Apple nonce; single use (TASK-71)."""

    __tablename__ = "sign_in_nonces"

    # SHA-256 of the raw nonce, which is what Apple's identity token carries.
    nonce_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class RefreshToken(Base):
    """One refresh token; only its SHA-256 hash is stored. Rotated on each use."""

    __tablename__ = "refresh_tokens"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), index=True)
    # All tokens descended from one sign-in; reuse of a revoked one revokes all.
    family_id: Mapped[UUID] = mapped_column(index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Set only when swapped for a newer token (not on logout or family revoke).
    rotated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class Trip(Base):
    """Shared photo album; the owner adds friends as members (TASK-62)."""

    __tablename__ = "trips"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(String(255))
    description: Mapped[str | None]
    cover_photo_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("photos.id", use_alter=True)
    )
    date_start: Mapped[date]
    date_end: Mapped[date]
    # The owner. Only the owner edits, adds and removes members, and deletes.
    created_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    members: Mapped[list["TripMember"]] = relationship(lazy="raise")

    __table_args__ = (CheckConstraint("date_end >= date_start", name="date_range"),)


class TripMember(Base):
    """A user's membership in one trip."""

    __tablename__ = "trip_members"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    trip_id: Mapped[UUID] = mapped_column(ForeignKey("trips.id"))
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), index=True)
    role: Mapped[str] = mapped_column(
        Enum(
            "owner",
            "member",
            name="member_role",
            native_enum=False,
            create_constraint=True,
        ),
        server_default="member",
    )
    joined_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    __table_args__ = (UniqueConstraint("trip_id", "user_id"),)


class Photo(Base):
    """Photo object keys, metadata and deduplication references."""

    __tablename__ = "photos"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    trip_id: Mapped[UUID] = mapped_column(ForeignKey("trips.id"), index=True)
    uploaded_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"), index=True)
    s3_key: Mapped[str]
    # Filled in by the processing job (TASK-8); empty while processing.
    thumbnail_s3_key: Mapped[str | None]
    phash: Mapped[str | None] = mapped_column(String(16))
    dhash: Mapped[str | None] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16), server_default=text("'processing'"))
    # Same bytes from the same person to the same album are one photo (TASK-6).
    content_sha256: Mapped[str | None] = mapped_column(String(64))
    duplicate_group_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("duplicate_groups.id"), index=True
    )
    width: Mapped[int]
    height: Mapped[int]
    file_size_bytes: Mapped[int] = mapped_column(BigInteger)
    taken_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    latitude: Mapped[float | None]
    longitude: Mapped[float | None]
    camera_model: Mapped[str | None]
    uploaded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    # When its processing job was last sent; empty until sent (TASK-87).
    queued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    faces: Mapped[list["FaceDetection"]] = relationship(
        foreign_keys="FaceDetection.photo_id", lazy="raise"
    )

    __table_args__ = (
        CheckConstraint("width > 0 AND height > 0", name="dimensions"),
        CheckConstraint("file_size_bytes > 0", name="file_size"),
        CheckConstraint("latitude BETWEEN -90 AND 90", name="latitude"),
        CheckConstraint("longitude BETWEEN -180 AND 180", name="longitude"),
        CheckConstraint("status IN ('processing', 'ready', 'failed')", name="status"),
        CheckConstraint(
            "status <> 'ready' OR "
            "(phash IS NOT NULL AND dhash IS NOT NULL "
            "AND thumbnail_s3_key IS NOT NULL)",
            name="ready_is_processed",
        ),
        UniqueConstraint("trip_id", "uploaded_by", "content_sha256"),
    )


class FaceDetection(Base):
    """Normalized face bounds and an on-device embedding; no raw crop."""

    __tablename__ = "face_detections"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    photo_id: Mapped[UUID] = mapped_column(ForeignKey("photos.id"), index=True)
    bounding_box: Mapped[dict[str, Any]] = mapped_column(JSONB)
    embedding: Mapped[list[float]] = mapped_column(Vector(512))
    cluster_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("face_clusters.id"), index=True
    )
    confidence: Mapped[float]

    __table_args__ = (
        CheckConstraint("confidence BETWEEN 0 AND 1", name="confidence"),
        CheckConstraint(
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
            name="bounding_box",
        ),
    )


class FaceCluster(Base):
    """One trip-scoped person cluster with an optional user claim."""

    __tablename__ = "face_clusters"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    trip_id: Mapped[UUID] = mapped_column(ForeignKey("trips.id"), index=True)
    representative_face_id: Mapped[UUID] = mapped_column(
        ForeignKey("face_detections.id", use_alter=True)
    )
    claimed_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"), index=True)
    face_count: Mapped[int] = mapped_column(server_default=text("0"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    __table_args__ = (CheckConstraint("face_count >= 0", name="face_count"),)


class DuplicateGroup(Base):
    """Trip-scoped duplicate group; best-photo selection is a later feature."""

    __tablename__ = "duplicate_groups"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    trip_id: Mapped[UUID] = mapped_column(ForeignKey("trips.id"), index=True)
    best_photo_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("photos.id", use_alter=True)
    )
    photo_count: Mapped[int] = mapped_column(server_default=text("0"))

    __table_args__ = (CheckConstraint("photo_count >= 0", name="photo_count"),)


class StorageCleanup(Base):
    """Stored files still to delete, kept until they are gone (TASK-87, TASK-88).

    Written in the same transaction as the change that orphans the files, so
    a broker outage or crash can't lose them; the sweep sends a job for each
    one that is due, and the job deletes the row once the files are gone.
    """

    __tablename__ = "storage_cleanups"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    keys: Mapped[list[str]] = mapped_column(ARRAY(Text))
    # When the sweep should (next) send it.
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
