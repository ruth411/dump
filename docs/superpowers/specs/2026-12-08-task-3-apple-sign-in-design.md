# TASK-3: Sign in with Apple — design

Date: 2026-12-08 · Task: TASK-3 · Epic: EPIC-1 (M1 Foundation)

## Why

Dump is an iPhone-only app. People need an account so trips, photos and face
claims belong to someone, and so they can delete everything later (PAGE-4).
TASK-4 (trips) and TASK-5 (iOS sign-in) build on this.

## Decisions made with the user

1. **Sign in with Apple is the only way in.** No email/password, no register or
   login endpoints. (Replaces the spec's register/login; PAGE-3 updated.)
2. **Refresh tokens are stored and rotated.** The server keeps a record of each
   refresh token and replaces it on every use, so sign-out, account deletion and
   a stolen token can end a session immediately.
3. **Built in-house with standard libraries** (approach A below), on the TASK-2
   backend.
4. **Face ID signs returning users in.** After the first Sign in with Apple, the
   iOS app stores the refresh token in the Keychain, protected so only Face ID
   (with passcode fallback) can release it. On launch, Face ID unlocks it and the
   app calls `/auth/refresh`. This is iOS work (TASK-5); the backend needs
   nothing extra. Passkeys (a separate Face ID sign-in method) are not in scope.

## Approaches considered

- **A. In-house with PyJWT (chosen).** PyJWT signs our access tokens and checks
  Apple's identity token against Apple's public keys. Fits the existing models,
  config and the spec's "JWT auth" decision.
- **B. fastapi-users.** Its Apple support assumes a web redirect flow, it has no
  stored refresh-token rotation, and it wants its own user table. Rejected.
- **C. Hosted auth (Auth0/Firebase/Supabase).** Adds a paid third party holding
  every sign-in and changes a "do not change without discussion" decision.
  Rejected.

## Goals

- `POST /api/v1/auth/apple`, `POST /api/v1/auth/refresh`, `POST /api/v1/auth/logout`.
- A reusable `get_current_user` dependency for later routes (TASK-4 onward).
- Tests that never call Apple.

## Non-goals

- Email/password, other providers, account linking, passkeys.
- Account deletion and revoking the user's Apple tokens with Apple (TASK-41).
- Profile editing, rate limiting, production secret management.

## Anti-goals

- Never store a refresh token in plain text, or a password of any kind.
- Never accept an Apple token without checking signature, issuer, audience,
  expiry and nonce.

## How it works

**Sign in** — `POST /api/v1/auth/apple`

Request: `{ identity_token, nonce, full_name?: { given_name?, family_name? } }`

1. Verify `identity_token` (RS256) with Apple's public keys from
   `https://appleid.apple.com/auth/keys` (cached by PyJWT's `PyJWKClient`):
   issuer `https://appleid.apple.com`, audience = `APPLE_BUNDLE_ID`, not expired,
   and the token's `nonce` claim equals SHA-256 of the request's `nonce`
   (protects against replayed tokens).
2. Find the user by Apple account ID (`sub`). If none, create one.
   - Email: from the token when present (may be a private relay address).
     Updated if Apple later reports a different one.
   - Display name: from `full_name` (Apple only gives it on the first sign-in,
     through the app, never in the token). *My call:* if none, use `"Dump user"`.
3. Issue a token pair (below).

**Refresh** — `POST /api/v1/auth/refresh` with `{ refresh_token }`
Valid, unexpired, unrevoked → revoke it and issue a new pair in the same
"family". *My call:* if an already-revoked token is presented (a sign it was
stolen and used twice), revoke the whole family, forcing a fresh sign-in.
Anything else → 401.

**Sign out** — `POST /api/v1/auth/logout` with `{ refresh_token }`
Revokes it. Always 204, even if unknown (nothing to leak).

**Token pair response**
`{ access_token, refresh_token, token_type: "bearer", expires_in, user: { id, email, display_name } }`

- Access token: JWT, HS256 signed with `JWT_SECRET`; claims `sub` (user id),
  `iat`, `exp`, `type: "access"`. *My call:* 15 minutes.
- Refresh token: 32 random bytes (`secrets.token_urlsafe`), opaque. Only its
  SHA-256 hash is stored. *My call:* 30 days.
- `get_current_user`: reads `Authorization: Bearer`, verifies the JWT, loads the
  user; 401 otherwise.

## Data changes — migration `0003` (forward-only)

- `users.apple_sub` — `String(255)`, unique. Nullable in the database so the
  migration works on databases that already have rows; the app always sets it.
- `users.email` — becomes nullable (Apple may not share it). The existing
  case-insensitive unique index stays.
- New table `refresh_tokens`: `id`, `user_id` → users, `family_id`, `token_hash`
  (unique), `expires_at`, `revoked_at` (nullable), `created_at`; index on
  `user_id` and `family_id`.

## Configuration

New required settings in `Settings` (not `DatabaseSettings`): `JWT_SECRET`
(at least 32 characters) and `APPLE_BUNDLE_ID`. Added to `.env.example`, the
CI workflow and the README.

## Code layout (per PAGE-5)

- `app/routers/auth.py` — thin handlers.
- `app/services/auth_service.py` — sign-in, refresh, logout, token creation.
- `app/services/apple.py` — Apple token verification, with the key lookup
  injectable so tests use a locally generated RSA key.
- `app/schemas/auth.py` — Pydantic request/response models.
- `app/dependencies.py` — `get_current_user`.
- New dependency: `PyJWT[crypto]`.

## Testing

- Unit: Apple verification accepts a valid fake token and rejects wrong
  audience, issuer, expired, bad signature and nonce mismatch; JWT round trip.
- Database (PostgreSQL CI): first sign-in creates a user; repeat sign-in finds
  the same one; refresh rotates; reused refresh token revokes the family;
  logout revokes; protected route accepts/rejects; migration `0003` preserves
  existing rows and models still match migrations.

## Left to the builder

Error message wording, exact module internals, and test fixture structure.
