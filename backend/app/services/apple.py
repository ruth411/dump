"""Verify Sign in with Apple identity tokens."""

import asyncio
import hashlib
import hmac
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import jwt

APPLE_ISSUER = "https://appleid.apple.com"
APPLE_KEYS_URL = "https://appleid.apple.com/auth/keys"

# Takes the raw identity token and returns the public key that signed it.
KeyResolver = Callable[[str], Any]


@dataclass(frozen=True)
class AppleIdentity:
    """Who Apple says signed in. email is absent if the person did not share it."""

    sub: str
    email: str | None
    # Apple says it confirmed the address; required to join an existing account.
    email_verified: bool = False


class InvalidAppleToken(Exception):
    """The token is not a valid Apple identity token for this app and nonce."""


class AppleKeysUnavailable(Exception):
    """Apple's public keys could not be fetched; the token was not judged."""


def apple_key_resolver() -> KeyResolver:
    """Look keys up at Apple, cached by PyJWKClient, with a 5-second timeout."""
    client = jwt.PyJWKClient(APPLE_KEYS_URL, cache_keys=True, timeout=5)
    return lambda token: client.get_signing_key_from_jwt(token).key


class AppleTokenVerifier:
    """Check signature, issuer, audience (bundle ID), expiry and nonce."""

    def __init__(self, bundle_id: str, key_resolver: KeyResolver | None = None):
        self._bundle_id = bundle_id
        self._key_resolver = key_resolver or apple_key_resolver()

    async def verify(self, identity_token: str, nonce: str) -> AppleIdentity:
        try:
            # Key lookup may block on the network; keep it off the event loop.
            key = await asyncio.to_thread(self._key_resolver, identity_token)
        except (jwt.PyJWKClientConnectionError, jwt.PyJWKSetError) as error:
            raise AppleKeysUnavailable from error
        except jwt.PyJWTError as error:  # e.g. unknown key ID, malformed token
            raise InvalidAppleToken from error
        except ValueError as error:  # Apple's reply was not valid JSON
            raise AppleKeysUnavailable from error
        try:
            claims = jwt.decode(
                identity_token,
                key,
                algorithms=["RS256"],
                audience=self._bundle_id,
                issuer=APPLE_ISSUER,
                options={"require": ["exp", "iat", "sub", "nonce"]},
            )
        except (jwt.PyJWTError, ValueError, TypeError) as error:
            raise InvalidAppleToken from error
        expected = hashlib.sha256(nonce.encode()).hexdigest()
        if not hmac.compare_digest(str(claims["nonce"]), expected):
            raise InvalidAppleToken("nonce mismatch")
        email = claims.get("email")
        # Apple has sent this claim both as a JSON boolean and as "true".
        verified = claims.get("email_verified") in (True, "true")
        return AppleIdentity(
            sub=str(claims["sub"]), email=email or None, email_verified=verified
        )
