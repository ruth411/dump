"""Apple identity token verification against a local fake Apple key."""

import json
import time

import jwt
import pytest
from conftest import TEST_BUNDLE_ID, TEST_NONCE, make_apple_token
from cryptography.hazmat.primitives.asymmetric import rsa

from app.services.apple import (
    AppleIdentity,
    AppleKeysUnavailable,
    AppleTokenVerifier,
    InvalidAppleToken,
)


def verifier_for(key: rsa.RSAPrivateKey) -> AppleTokenVerifier:
    return AppleTokenVerifier(TEST_BUNDLE_ID, key_resolver=lambda _: key.public_key())


async def test_valid_token(apple_key: rsa.RSAPrivateKey) -> None:
    identity = await verifier_for(apple_key).verify(
        make_apple_token(apple_key), TEST_NONCE
    )
    assert identity == AppleIdentity(
        "apple-sub-1", "a@privaterelay.appleid.com", email_verified=True
    )


@pytest.mark.parametrize(
    ("claim", "verified"),
    [(True, True), ("true", True), (False, False), ("false", False), (None, False)],
)
async def test_email_verified_claim(
    apple_key: rsa.RSAPrivateKey, claim: object, verified: bool
) -> None:
    """TASK-69: Apple sends email_verified as a boolean or as a string."""
    token = make_apple_token(apple_key, email_verified=claim)
    identity = await verifier_for(apple_key).verify(token, TEST_NONCE)
    assert identity.email_verified is verified


async def test_token_without_email(apple_key: rsa.RSAPrivateKey) -> None:
    token = make_apple_token(apple_key, email=None)
    identity = await verifier_for(apple_key).verify(token, TEST_NONCE)
    assert identity.email is None


@pytest.mark.parametrize(
    "case",
    ["wrong_audience", "wrong_issuer", "expired", "nonce", "other_key", "hs256"],
)
async def test_rejects(apple_key: rsa.RSAPrivateKey, case: str) -> None:
    nonce = TEST_NONCE
    if case == "wrong_audience":
        token = make_apple_token(apple_key, aud="com.example.other")
    elif case == "wrong_issuer":
        token = make_apple_token(apple_key, iss="https://evil.example")
    elif case == "expired":
        token = make_apple_token(apple_key, exp=int(time.time()) - 60)
    elif case == "nonce":
        token, nonce = make_apple_token(apple_key), "other"
    elif case == "other_key":
        other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        token = make_apple_token(other)
    else:
        token = jwt.encode({"sub": "x"}, "s" * 32, algorithm="HS256")
    with pytest.raises(InvalidAppleToken):
        await verifier_for(apple_key).verify(token, nonce)


async def test_key_lookup_failure_is_invalid_token(
    apple_key: rsa.RSAPrivateKey,
) -> None:
    def unknown_key(_: str) -> object:
        raise jwt.PyJWKClientError("Unable to find a signing key")

    def network_down(_: str) -> object:
        raise jwt.PyJWKClientConnectionError("Fail to fetch data from the url")

    token = make_apple_token(apple_key)
    with pytest.raises(InvalidAppleToken):
        await AppleTokenVerifier(TEST_BUNDLE_ID, unknown_key).verify(token, TEST_NONCE)
    with pytest.raises(AppleKeysUnavailable):
        await AppleTokenVerifier(TEST_BUNDLE_ID, network_down).verify(token, TEST_NONCE)


@pytest.mark.parametrize(
    "error",
    [
        json.JSONDecodeError("Expecting value", "<html>", 0),
        jwt.PyJWKSetError("The JWK Set did not contain any usable keys"),
    ],
)
async def test_broken_key_response_is_unavailable(
    apple_key: rsa.RSAPrivateKey, error: Exception
) -> None:
    """TASK-69: a garbled reply from Apple is Apple's outage (503), not a bad token."""

    def broken(_: str) -> object:
        raise error

    with pytest.raises(AppleKeysUnavailable):
        await AppleTokenVerifier(TEST_BUNDLE_ID, broken).verify(
            make_apple_token(apple_key), TEST_NONCE
        )
