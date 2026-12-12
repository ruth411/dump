# Dump backend

FastAPI and async SQLAlchemy foundation for `dump.md`. The schema contains the
specified entities and a 512-dimensional pgvector column. Authentication and trip
management are included; photo uploads and face processing belong to later tasks.

## Albums (trips)

An album is a trip. Whoever creates it is the owner, and the owner adds friends as
members; there are no invite codes. Every route needs `Authorization: Bearer TOKEN`
and a Dump ID (403 `Choose a Dump ID first`).

| Route | Who | Behavior |
| --- | --- | --- |
| `POST /api/v1/trips` | anyone | Create with `name`, `date_start`, `date_end`, optional `description`; you become the owner. 201 |
| `GET /api/v1/trips` | anyone | Albums you belong to, newest first |
| `GET /api/v1/trips/{id}` | members | Album details |
| `PATCH /api/v1/trips/{id}` | owner | Only the fields sent change. `description` and `cover_photo_id` can be sent as null to clear them; the cover must be a photo in this album |
| `GET /api/v1/trips/{id}/members` | members | Public profiles with `dump_id`, never email |
| `POST /api/v1/trips/{id}/members` | owner | `{"user_id": ...}` adds one of your friends at once. 201, or 200 if already a member. Non-friends: 422 |
| `DELETE /api/v1/trips/{id}/members/{user_id}` | owner | Removes a member (not the owner). 204 |
| `POST /api/v1/trips/{id}/leave` | members | You leave. 204. The owner can't leave (422); they delete instead |
| `DELETE /api/v1/trips/{id}` | owner | Deletes the album with everyone's photos in it. 204 |

People who are not members get 404, so they can't tell an album exists; members
who are not the owner get 403 for owner actions. Invalid names, dates, covers, a
null name or date, or an end date before the start return 422.

When a member leaves or is removed, the photos they uploaded and their face tags
stay in the album; they just lose access in Dump. Unfriending someone doesn't
remove them from albums. Deleting an album also deletes its stored photo
files (originals and thumbnails). Their keys are saved in `storage_cleanups`
in the same transaction, and the worker deletes the files afterwards. The row
stays until that succeeds, so a storage or broker outage only delays it
(TASK-73, TASK-87).

## Run with Docker

From `backend/`:

```sh
cp .env.example .env
# Replace the password placeholders; keep POSTGRES_PASSWORD and DATABASE_URL aligned.
docker compose up -d postgres redis minio
docker compose build
docker compose run --rm api alembic upgrade head
docker compose run --rm api python -m app.services.storage   # creates the photo bucket
docker compose up -d api worker beat
```

The database hostname in `.env` is `postgres` and Redis is `redis`, matching the
Compose service names. URL-encode special characters in DSN credentials.
All published ports bind to localhost. API: <http://localhost:8000/docs>.
MinIO console: <http://localhost:9001>. Locally, photos are stored in MinIO with
its root account (`S3_ACCESS_KEY`/`S3_SECRET_KEY` in `.env`); for AWS, leave
`S3_ENDPOINT_URL` out and use an IAM key limited to the bucket. Every file is
written with server-side encryption (AES-256); MinIO needs `MINIO_KMS_SECRET_KEY`
for that.

`GET /health` reports process liveness, not database, storage or worker readiness.
Startup creates no tables; apply Alembic migrations explicitly before using data.
The worker runs photo processing and the daily sign-in clean-up. Local named volumes persist
across `docker compose down`; `down -v` deletes local data.

These services are a local development setup, not a production deployment.
Redis has no password and MinIO uses its local root account. Configure production
credentials, TLS and storage encryption in the security/deployment work.
MinIO is built from its pinned upstream `RELEASE.2025-10-15T17-29-55Z` source
because the former Docker Hub image is unavailable. The first build downloads Go
dependencies and takes longer. The upstream [source build instructions](https://github.com/minio/minio#source-only-distribution)
describe this distribution. Other base image tags track their release families;
pin verified image digests before deployment.

## Photo uploads

`POST /api/v1/trips/{trip_id}/photos` takes a multipart form with up to 10 files
in the field `files`, each a JPEG, PNG or HEIC of up to 50 MB. Album members only
(others get 404). The reply has one result per file, in order:

| `outcome` | Meaning |
| --- | --- |
| `accepted` | A new photo; `photo.status` is `processing` until the worker is done. |
| `already_uploaded` | You sent these exact bytes to this album before; `photo` is that one. Retrying an upload is safe. |
| `rejected` | Not stored; `error` says why. Other files in the batch are still kept. |

Originals are stored at `trips/{trip_id}/photos/{photo_id}/original`.

After the upload, the worker finishes each photo (TASK-8). It:

- turns it upright using its EXIF orientation;
- computes the pHash and dHash fingerprints;
- reads the time it was taken, its GPS position and the camera;
- stores a JPEG thumbnail of at most 512 px, with no metadata, at `.../thumbnail.jpg`.

The status then becomes `ready`.

Duplicates (TASK-7) are found within the album:

- **Score.** Each finished photo is compared with the album's other ready photos. The score is a weighted average of:
  - pHash, weight 0.4;
  - dHash, weight 0.3;
  - closeness in time, weight 0.2, falling to zero at 5 minutes;
  - closeness in place, weight 0.1, falling to zero at 100 m.

  Only the signals both photos have are used.
- **Duplicate.** A score above 0.85 is a duplicate.
- **Groups.** The photo joins its matches' group, and groups it links are merged. `photo_count` is kept up to date.
- **One at a time.** Photos in one album are grouped one at a time, under a lock.

Time zones: a time with an EXIF offset is converted to UTC. A time without an offset is stored as if it were UTC, so its clock time is kept.

Errors:

- A damaged file is marked `failed` straight away.
- Storage or database trouble is retried five times over about a quarter of an hour, and the photo is marked `failed` after that.

Jobs can't be lost (TASK-87):

- **What's owed is saved first.** A photo still `processing` is owed a processing job, and a `storage_cleanups` row is owed a file deletion. Both are saved in the same transaction as the upload or deletion.
- **Sent straight away.** The API sends the job as soon as it commits. If Redis is down, the request still succeeds.
- **The sweep catches the rest.** Every minute, `beat` runs a sweep (`send_pending_photo_jobs`). It sends:
  - a photo whose job was never sent, after one minute;
  - a photo still processing 20 minutes after its job was sent;
  - a clean-up that isn't done, every 10 minutes.

  Running a job twice is harmless.
Each file is saved on its own. If storage fails partway through, the request returns 503, but the files before it stay saved, so a retry reports them as `already_uploaded`.

The failed file can't be left behind. Before a file is written to storage, it's listed in `storage_cleanups`, and saving its photo removes it from that list. A file that is never saved is deleted by the sweep:

- at the next sweep, if the write failed (it may still have been stored);
- after an hour, if the upload stopped without saying why (TASK-88).

## Auth settings

Sign-in needs two settings in `.env` (see `.env.example`):

- `JWT_SECRET` — signs access tokens; at least 32 characters. Generate one with
  `python -c "import secrets; print(secrets.token_urlsafe(48))"` and keep it out of Git.
- `APPLE_BUNDLE_ID` — the iOS app's bundle ID. Apple identity tokens must be issued
  for this ID.

## Auth API

Sign in with Apple is the only sign-in method. All bodies are JSON.

| Endpoint | Body | Success |
|---|---|---|
| `POST /api/v1/auth/nonce` | none | 200 `{nonce, expires_in}`: a single-use nonce, valid 10 minutes |
| `POST /api/v1/auth/apple` | `identity_token`, `nonce` (the raw nonce from `/auth/nonce` that the app gave Apple; single use), optional `full_name {given_name, family_name}` (Apple shares it on first sign-in only) | 200 token response |
| `POST /api/v1/auth/refresh` | `refresh_token` | 200 token response; the old refresh token stops working |
| `POST /api/v1/auth/logout` | `refresh_token` | 204, even for unknown tokens |

Token response: `access_token` (JWT, 15 minutes), `refresh_token` (opaque, 30 days,
single use), `token_type: "bearer"`, `expires_in` (seconds), `user {id, email, display_name, avatar_url, dump_id}`.
Send `Authorization: Bearer <access_token>` to protected routes. Invalid tokens get 401;
if Apple's keys can't be fetched, `/auth/apple` returns 503.

Presenting a refresh token that was already used ends that whole sign-in (every
token rotated from it); the app must then show Sign in with Apple again. One
exception (TASK-72): if the token was swapped for a newer one less than 60 seconds
ago, the retry gets that same newer refresh token again (with a fresh access
token), so a lost reply doesn't sign anyone out. If the newer token was itself
already swapped, the retry gets 401 and the sign-in stays valid. Logging out with
any token of a sign-in ends the whole sign-in.

## Dump IDs — TASK-60

A Dump ID (shown as `@sam_lee`) is how people find each other. It is 3–20
characters: lowercase letters, digits, `_` and `.`, starting with a letter. Input
is trimmed and lowercased, so it is unique ignoring case. It is chosen once;
`dump_id` is `null` until then, and trip routes answer 403 `Choose a Dump ID first`.

| Endpoint | Success | Errors |
|---|---|---|
| `GET /api/v1/me` | Your profile: `id, email, display_name, avatar_url, dump_id` | 401 |
| `PUT /api/v1/me/dump-id` with `{"dump_id": "sam_lee"}` | Your updated profile | 409 `Dump ID is taken`, 409 `Dump ID already chosen`, 422 invalid |
| `GET /api/v1/users/by-dump-id/{dump_id}` | Public profile: `id, dump_id, display_name, avatar_url` (never email) | 404 `No one has that Dump ID` |

Lookup is exact match only (ignoring case): no partial search or browsing.

## Friends — TASK-61

Friends are added by Dump ID and must accept. All routes need sign-in and a Dump
ID (403 `Choose a Dump ID first`). Requests and friends show public profiles only.

| Endpoint | Result |
|---|---|
| `POST /api/v1/friends/requests` with `{"dump_id": "alex"}` | 201 new request. 200 if it already exists, you're already friends, or they had asked you (that accepts theirs). 404 unknown Dump ID; 400 yourself |
| `GET /api/v1/friends/requests` | Pending `{incoming, outgoing}`; each has `id, status, from_user, to_user, created_at, accepted_at` |
| `POST /api/v1/friends/requests/{id}/accept` | 200; only the person asked |
| `POST /api/v1/friends/requests/{id}/decline` | 204; only the person asked. The request is deleted, so it can be sent again |
| `DELETE /api/v1/friends/requests/{id}` | 204; the sender cancels their pending request |
| `GET /api/v1/friends` | `[{user, since}]`, sorted by Dump ID |
| `DELETE /api/v1/friends/{user_id}` | 204; either friend. Shared albums are not affected |

Requests you may not act on, or that are no longer pending, return 404.

## Python development and checks

Use Python 3.12+ (the system `python3` may be older):

```sh
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
pytest
ruff check .
ruff format --check .
```

For host-run API/Alembic commands, override `DATABASE_URL` to use `localhost`
instead of `postgres`, and `REDIS_URL` to use `localhost` instead of `redis`.
Then use `alembic upgrade head`, `uvicorn app.main:app --reload`, or
`celery -A app.tasks:celery_app worker --loglevel=info` (and `beat` in place of
`worker` for scheduled jobs; the worker needs only `REDIS_URL` to start).

Scheduled jobs: every day at 03:17 UTC, refresh tokens more than 7 days past
expiry and expired sign-in nonces are deleted (TASK-70). Swapped tokens that
haven't expired are kept, because presenting one is how a stolen token is caught.

Offline migration SQL (does not require a running database):

```sh
alembic upgrade head --sql
```

Integration tests require a disposable PostgreSQL 16 database with pgvector
installed and permission to create the extension and a temporary schema:

```sh
TEST_DATABASE_URL='postgresql+asyncpg://USER:PASSWORD@localhost:5432/dump_test' pytest
```

These tests migrate into a randomly named schema and remove only that schema.
They check model/migration agreement, invite and membership uniqueness, dates,
restricted deletion, face bounds and vector persistence. Without this environment
variable they are skipped; do not point tests at a production database.

## Schema boundaries

Claim IDs are derived from `User.claimed_clusters`, avoiding duplicate claim
storage. Relationships use `lazy="raise"`; explicitly load them in async queries.
Photo/group/cluster cross-trip consistency and claim authorization must be
enforced in the future services; these foreign keys establish existence only.
Deletion has no cascading data removal while shared-data ownership is unresolved.
Schema changes are forward-only: add a revision to correct an applied migration.
Revision `0001` matches the original published schema. Revision `0002` applies the
bounding-box CHECK fix and membership constraint rename without deleting rows.
Run `alembic upgrade head` for both fresh databases and databases already at
either published `0001` variant; do not recreate an existing database to upgrade.
Future auth fields, vector search indexes, counters and gallery queries belong
to their feature tasks, with no unsupported API/model choice made here.

The `Backend validation` GitHub Actions workflow runs the full suite against
PostgreSQL 16 + pgvector, checks fresh/existing-database migration paths, builds
the Docker image, and checks the API, MinIO and Celery worker. Its PostgreSQL URL
is explicitly configured so integration tests run instead of being skipped.
