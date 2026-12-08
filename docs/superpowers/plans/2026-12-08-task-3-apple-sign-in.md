# TASK-3 Sign in with Apple Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add Sign in with Apple, refresh-token rotation, logout and a `get_current_user` dependency to the FastAPI backend.

**Architecture:** Thin router (`app/routers/auth.py`) over services: `apple.py` verifies Apple identity tokens with an injectable key lookup, `tokens.py` makes access JWTs and opaque refresh tokens, `auth_service.py` owns users and the `refresh_tokens` table. Migration `0003` adds `users.apple_sub`, makes `users.email` nullable and creates `refresh_tokens`.

**Tech Stack:** Python 3.12, FastAPI, SQLAlchemy 2.0 async + asyncpg, Alembic, PyJWT[crypto], pytest + httpx, PostgreSQL 16 (CI).

**Spec:** `docs/superpowers/specs/2026-12-08-task-3-apple-sign-in-design.md`

## Global Constraints

- All work and commits on branch `dev`; commit messages start with `TASK-3:` and end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Migrations are forward-only. `0001` and `0002` must not change (`test_published_initial_migration_is_unchanged` checks `0001`'s hash).
- Endpoints: `POST /api/v1/auth/apple`, `POST /api/v1/auth/refresh`, `POST /api/v1/auth/logout`. No email/password anywhere.
- Apple token: RS256, issuer `https://appleid.apple.com`, audience = `APPLE_BUNDLE_ID`, keys from `https://appleid.apple.com/auth/keys`, `nonce` claim == SHA-256 hex of the request nonce.
- Access token: HS256 with `JWT_SECRET`, claims `sub` (user UUID str), `iat`, `exp`, `type="access"`, lifetime 15 minutes. Refresh token: `secrets.token_urlsafe(32)`, stored only as SHA-256 hex, lifetime 30 days.
- Default display name when Apple gives none: `"Dump user"`.
- `JWT_SECRET` must be at least 32 characters. Never log or return secrets or raw refresh tokens except in the issuing response.
- Tests never contact Apple. Lint: `ruff check .` and `ruff format --check .` must pass.
- Route handlers stay thin; logic lives in `app/services/` (PAGE-5).

## Review Focus

1. **Two refreshes with the same token at once** (app retry, double tap): exactly one succeeds; the other is treated as reuse. → Task 4 test `test_concurrent_refresh_only_one_wins` (row lock with `SELECT … FOR UPDATE`).
2. **Apple email already belongs to another account.** Per the user's decision, an account with that email and no `apple_sub` is joined (gets this `apple_sub`). If the owner already has a different `apple_sub`, the new user is created with `email = None` rather than failing. → Task 4 tests `test_sign_in_joins_account_with_same_email` and `test_sign_in_with_email_owned_by_other_apple_id`.
3. **Returning sign-in without name or email** (Apple's normal behaviour after the first time): existing name and email are kept, not overwritten with `None`/"Dump user". → Task 4 test `test_returning_sign_in_keeps_profile`.
4. **Access token misuse:** a refresh token, expired token, wrong-secret token, or token for a deleted user on a protected route → 401 with `WWW-Authenticate: Bearer`, never 500. → Task 5 test `test_protected_route_rejects_bad_tokens`.
5. **Apple key lookup fails** (network down, unknown `kid`): `/auth/apple` returns 401 (or 503 for network failure), never 500 or a hang. → Task 3 test `test_key_lookup_failure_is_invalid_token`; the default resolver uses a 5-second timeout.

---

### Task 1: Settings, dependency and shared test fixtures

**Files:**
- Modify: `backend/app/config.py`, `backend/requirements.txt`, `backend/.env.example`, `backend/README.md`
- Create: `backend/tests/conftest.py` (move the `database` fixture, `schema_snapshot`/`SCHEMA_SNAPSHOT` and `seed_trip` here from `tests/test_database.py`, unchanged)
- Test: `backend/tests/test_app.py`

**Interfaces:**
- Produces: `Settings.jwt_secret: SecretStr` (min length 32), `Settings.apple_bundle_id: str` (min length 1). Test helper `settings()` in `tests/test_app.py` passes `jwt_secret="x" * 32`, `apple_bundle_id="com.example.dump"`. Fixtures `database`, helpers `schema_snapshot`, `seed_trip` importable/available from `conftest.py`.

- [ ] **Step 1: Write failing tests** in `tests/test_app.py`:

```python
def test_auth_settings_required_and_secret_hidden(monkeypatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://localhost/dump_test")
    monkeypatch.setenv("REDIS_URL", "redis://localhost:6379/0")
    monkeypatch.delenv("JWT_SECRET", raising=False)
    monkeypatch.delenv("APPLE_BUNDLE_ID", raising=False)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, jwt_secret="short", apple_bundle_id="com.example.dump")
    ok = Settings(_env_file=None, jwt_secret="s" * 32, apple_bundle_id="com.example.dump")
    assert "s" * 32 not in repr(ok)
```

- [ ] **Step 2: Run** `cd backend && .venv/bin/pytest tests/test_app.py -q` — expect the new test to FAIL.
- [ ] **Step 3: Implement.** Add both fields to `Settings` (not `DatabaseSettings`). Add `PyJWT[crypto]>=2.10,<3` to `requirements.txt` and install it. Add `JWT_SECRET=replace-with-at-least-32-random-characters` and `APPLE_BUNDLE_ID=com.example.dump` to `.env.example` (CI copies this file). Update `settings()` in `tests/test_app.py`. Move fixtures to `conftest.py`. Add a README "Auth settings" paragraph (what each setting is; generate a secret with `python -c "import secrets; print(secrets.token_urlsafe(48))"`).
- [ ] **Step 4: Run** `.venv/bin/pytest -q && .venv/bin/ruff check . && .venv/bin/ruff format --check .` — all pass (database tests skip without `TEST_DATABASE_URL`).
- [ ] **Step 5: Commit** `TASK-3: Add auth settings and PyJWT`.

### Task 2: User Apple ID, refresh-token table, migration 0003

**Files:**
- Modify: `backend/app/models/entities.py`, `backend/app/models/__init__.py`, `backend/tests/test_database.py`, `backend/tests/test_models.py`
- Create: `backend/alembic/versions/0003_apple_sign_in.py`

**Interfaces:**
- Produces: `User.apple_sub: Mapped[str | None]` (`String(255)`, unique constraint `uq_users_apple_sub`), `User.email: Mapped[str | None]`. Model `RefreshToken` (table `refresh_tokens`): `id: UUID` pk default uuid4, `user_id: UUID` FK `users.id` indexed, `family_id: UUID` indexed, `token_hash: str` `String(64)` unique, `expires_at: datetime` tz, `revoked_at: datetime | None` tz, `created_at: datetime` tz server default now. Exported from `app.models`.

- [ ] **Step 1: Write failing tests.**
  - `tests/test_models.py`: `test_apple_sign_in_migration_sql` — offline SQL for `0002:head` contains `ADD COLUMN apple_sub`, `CREATE TABLE refresh_tokens`, `ALTER COLUMN email DROP NOT NULL`, `version_num='0003'`, and no `DROP TABLE`.
  - `tests/test_database.py`: `test_upgrade_from_0002_preserves_users` — parametrize `database` with `"0002"`, insert a user (no `apple_sub`), upgrade to head, assert the user row is unchanged with `apple_sub is None`, and `compare_metadata` (with `compare_server_default`) returns `[]`.
  - Change `test_upgrade_from_original_0001_preserves_rows` to assert the head revision via `ScriptDirectory.from_config(config).get_current_head()` instead of the literal `"0002"`.
- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_models.py -q` — new test FAILS.
- [ ] **Step 3: Implement** the model changes and migration `0003` (`down_revision = "0002"`; `downgrade` raises `RuntimeError("Migrations are forward-only")` like `0002`). Constraint names must follow the naming convention so the drift tests pass.
- [ ] **Step 4: Run** unit tests, then the full suite against PostgreSQL (start a throwaway `pgvector/pgvector:pg16` container on port 55432 and set `TEST_DATABASE_URL`); expect all pass, including both drift tests.
- [ ] **Step 5: Commit** `TASK-3: Add Apple ID and refresh tokens (migration 0003)`.

### Task 3: Apple identity token verification

**Files:**
- Create: `backend/app/services/__init__.py`, `backend/app/services/apple.py`
- Test: `backend/tests/test_apple.py`

**Interfaces:**
- Produces:
  - `APPLE_ISSUER = "https://appleid.apple.com"`, `APPLE_KEYS_URL = "https://appleid.apple.com/auth/keys"`
  - `@dataclass(frozen=True) class AppleIdentity: sub: str; email: str | None`
  - `class InvalidAppleToken(Exception)`, `class AppleKeysUnavailable(Exception)`
  - `KeyResolver = Callable[[str], Any]` (takes the raw token, returns a public key)
  - `class AppleTokenVerifier: __init__(self, bundle_id: str, key_resolver: KeyResolver | None = None)`; `async def verify(self, identity_token: str, nonce: str) -> AppleIdentity`
  - Default resolver: `PyJWKClient(APPLE_KEYS_URL, cache_keys=True, timeout=5).get_signing_key_from_jwt(token).key`, called via `asyncio.to_thread`. `PyJWKClientConnectionError` → `AppleKeysUnavailable`; any other key or decode error → `InvalidAppleToken`.

- [ ] **Step 1: Write failing tests** in `tests/test_apple.py`. A fixture generates an RSA key with `cryptography`, and a helper `make_token(**overrides)` signs claims `{iss: APPLE_ISSUER, aud: "com.example.dump", sub: "apple-sub-1", email: "a@privaterelay.appleid.com", nonce: sha256("n-1"), iat: now, exp: now+5min}` with RS256. Tests:
  - `test_valid_token` → `AppleIdentity("apple-sub-1", "a@privaterelay.appleid.com")`
  - `test_token_without_email` → `email is None`
  - parametrized `test_rejects` over: wrong `aud`, wrong `iss`, expired, nonce mismatch (`verify(..., "other")`), signed by a different key, `alg` HS256 → each raises `InvalidAppleToken`
  - `test_key_lookup_failure_is_invalid_token` — resolver raising `jwt.PyJWKClientError` → `InvalidAppleToken`; resolver raising `jwt.PyJWKClientConnectionError` → `AppleKeysUnavailable`
- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_apple.py -q` — FAIL (module missing).
- [ ] **Step 3: Implement** `apple.py`. Decode with `algorithms=["RS256"]`, `audience=bundle_id`, `issuer=APPLE_ISSUER`, `options={"require": ["exp", "iat", "sub", "nonce"]}`; compare nonce with `hmac.compare_digest`.
- [ ] **Step 4: Run** the test file — PASS; lint passes.
- [ ] **Step 5: Commit** `TASK-3: Verify Apple identity tokens`.

### Task 4: Tokens and auth service

**Files:**
- Create: `backend/app/services/tokens.py`, `backend/app/services/auth_service.py`
- Test: `backend/tests/test_tokens.py` (unit), `backend/tests/test_auth_service.py` (database; same skip marker as `test_database.py`)

**Interfaces:**
- Consumes: `AppleIdentity` (Task 3); `User`, `RefreshToken` (Task 2).
- Produces:
  - `tokens.py`: `ACCESS_TOKEN_TTL = timedelta(minutes=15)`, `REFRESH_TOKEN_TTL = timedelta(days=30)`, `class InvalidAccessToken(Exception)`, `create_access_token(user_id: UUID, secret: str, now: datetime) -> str`, `decode_access_token(token: str, secret: str) -> UUID` (requires `type == "access"`), `new_refresh_token() -> tuple[str, str]` (raw, hash), `hash_refresh_token(raw: str) -> str`.
  - `auth_service.py`: `DEFAULT_DISPLAY_NAME = "Dump user"`, `class InvalidRefreshToken(Exception)`, `@dataclass(frozen=True) class TokenPair: access_token: str; refresh_token: str; expires_in: int; user: User`, and:
    - `async def sign_in_with_apple(session: AsyncSession, identity: AppleIdentity, display_name: str | None, secret: str, now: datetime | None = None) -> TokenPair`
    - `async def refresh(session: AsyncSession, raw_token: str, secret: str, now: datetime | None = None) -> TokenPair`
    - `async def logout(session: AsyncSession, raw_token: str, now: datetime | None = None) -> None`
  - Each service function commits its own transaction.

Sign-in rules: find user by `apple_sub`; if found, update `email` only when Apple sent one and no other user has it (case-insensitive), never touch `display_name`. If not found: if Apple sent an email owned by a user with `apple_sub IS NULL`, set that user's `apple_sub` (join, per user decision); if owned by a user with a different `apple_sub`, create the new user with `email=None`; otherwise create with Apple's email. New users get `display_name or DEFAULT_DISPLAY_NAME`. Issue a pair in a new `family_id`.

Refresh rules: look up by hash with `SELECT … FOR UPDATE`. Unknown or expired → `InvalidRefreshToken`. Already revoked → revoke every unrevoked token in that family, commit, then raise `InvalidRefreshToken`. Otherwise set `revoked_at = now` and issue a new pair in the same family.

- [ ] **Step 1: Write failing unit tests** in `tests/test_tokens.py`: access-token round trip returns the UUID; expired token, wrong secret, and a token with `type="refresh"` each raise `InvalidAccessToken`; `new_refresh_token()` returns distinct values each call and `hash_refresh_token(raw) == hash`, with a 64-char hex hash.
- [ ] **Step 2: Write failing database tests** in `tests/test_auth_service.py` (use an `AsyncSession(bind=database, join_transaction_mode="create_savepoint")` fixture):
  - `test_first_sign_in_creates_user` — new user with Apple email and given name; one refresh-token row stored, whose hash ≠ raw token.
  - `test_returning_sign_in_keeps_profile` — second sign-in with `email=None`, `display_name=None` returns the same user id, name and email unchanged.
  - `test_sign_in_without_name_uses_default` — `display_name == "Dump user"`.
  - `test_sign_in_joins_account_with_same_email` — pre-existing user (no `apple_sub`) with `SAM@example.com`; Apple email `sam@example.com` → same user id, `apple_sub` set.
  - `test_sign_in_with_email_owned_by_other_apple_id` — new user created with `email is None`.
  - `test_refresh_rotates` — new pair returned; old raw token now raises `InvalidRefreshToken`.
  - `test_reused_refresh_token_revokes_family` — rotate A→B, present A → raises; then B also raises.
  - `test_expired_refresh_token_rejected` — `now` past 30 days → raises.
  - `test_logout_revokes_and_is_idempotent` — after logout the token can't refresh; logging out an unknown token returns `None`.
  - `test_concurrent_refresh_only_one_wins` — two engines/sessions run `refresh` on the same token with `asyncio.gather`; exactly one returns a `TokenPair`, the other raises.
- [ ] **Step 3: Run** both files — FAIL (modules missing).
- [ ] **Step 4: Implement** `tokens.py` then `auth_service.py`.
- [ ] **Step 5: Run** unit tests locally and database tests against the throwaway PostgreSQL — all pass; lint passes.
- [ ] **Step 6: Commit** `TASK-3: Add token issuing, rotation and sign-in service`.

### Task 5: Auth routes, current-user dependency and app wiring

**Files:**
- Create: `backend/app/schemas/__init__.py`, `backend/app/schemas/auth.py`, `backend/app/routers/__init__.py`, `backend/app/routers/auth.py`, `backend/app/dependencies.py`
- Modify: `backend/app/main.py`, `backend/README.md`, `backend/tests/test_app.py`
- Test: `backend/tests/test_auth_api.py`

**Interfaces:**
- Consumes: Tasks 3–4.
- Produces:
  - Schemas: `FullName(given_name: str | None = None, family_name: str | None = None)`; `AppleSignInRequest(identity_token: str, nonce: str, full_name: FullName | None = None)`; `RefreshRequest(refresh_token: str)`; `UserOut(id: UUID, email: str | None, display_name: str)`; `TokenResponse(access_token: str, refresh_token: str, token_type: Literal["bearer"] = "bearer", expires_in: int, user: UserOut)`. Display name = given + family joined with a space, stripped; empty → `None`.
  - `create_app(settings: Settings | None = None, apple_verifier: AppleTokenVerifier | None = None)`; lifespan sets `app.state.settings` and `app.state.apple_verifier` (default `AppleTokenVerifier(settings.apple_bundle_id)`).
  - `app/dependencies.py`: `get_settings(request) -> Settings`, `get_apple_verifier(request) -> AppleTokenVerifier`, `async def get_current_user(credentials = Depends(HTTPBearer(auto_error=False)), session = Depends(get_session), settings = Depends(get_settings)) -> User` — 401 with `WWW-Authenticate: Bearer` for missing/invalid token or missing user.
  - Routes under `/api/v1/auth`: `POST /apple` → 200 `TokenResponse`; `POST /refresh` → 200 `TokenResponse`; `POST /logout` → 204. `InvalidAppleToken`/`InvalidRefreshToken` → 401; `AppleKeysUnavailable` → 503.

- [ ] **Step 1: Write failing tests** in `tests/test_auth_api.py` (database marker). Build the app with `create_app(test_settings, AppleTokenVerifier("com.example.dump", key_resolver=<test key>))`, override `get_session` to yield the savepoint session, and reuse Task 3's `make_token` (move it to `conftest.py`). Tests:
  - `test_apple_sign_in_returns_tokens` — 200; body has `token_type == "bearer"`, `expires_in == 900`, `user.display_name == "Sam Lee"` for `full_name {"given_name": "Sam", "family_name": "Lee"}`.
  - `test_apple_sign_in_rejects_bad_token` — 401.
  - `test_refresh_and_logout_flow` — refresh 200 with a new refresh token; logout 204; refresh with the logged-out token 401.
  - `test_protected_route_accepts_access_token` — a test-only route `GET /me` depending on `get_current_user` returns the user id.
  - `test_protected_route_rejects_bad_tokens` — no header, garbage, refresh token used as bearer, expired access token, wrong-secret token, and a valid token whose user was deleted → each 401 with `WWW-Authenticate: Bearer`.
  - Update `test_health_and_openapi_without_database_connection`: paths == `{"/health", "/api/v1/auth/apple", "/api/v1/auth/refresh", "/api/v1/auth/logout"}`.
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement** schemas, dependencies, router and `main.py` wiring; add an "Auth API" section to the README listing the three endpoints and request/response shapes.
- [ ] **Step 4: Run** the full suite against PostgreSQL plus lint — all pass.
- [ ] **Step 5: Commit** `TASK-3: Add Sign in with Apple, refresh and logout endpoints`.
- [ ] **Step 6: Push** `dev` and confirm the "Backend validation" workflow passes (`gh run list --branch dev --limit 1`). Move TASK-3 to In Review with a tracker comment listing commits and test results.
