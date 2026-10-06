from __future__ import annotations

import json

import jwt
from jwt.algorithms import RSAAlgorithm


def test_generated_key_signs_and_its_public_jwk_verifies():
    from app.auth.group_sources import okta_keys

    pem = okta_keys.generate_signing_key()
    assert pem.startswith("-----BEGIN PRIVATE KEY-----")
    jwk = okta_keys.public_jwk(pem)
    assert set(jwk) == {"kty", "n", "e", "kid", "use", "alg"}
    assert (jwk["kty"], jwk["use"], jwk["alg"]) == ("RSA", "sig", "RS256")
    token = jwt.encode({"sub": "x"}, pem, algorithm="RS256", headers={"kid": jwk["kid"]})
    public = RSAAlgorithm.from_jwk(json.dumps(jwk))
    assert jwt.decode(token, public, algorithms=["RS256"])["sub"] == "x"


def test_public_jwk_carries_no_private_material():
    from app.auth.group_sources import okta_keys

    jwk = okta_keys.public_jwk(okta_keys.generate_signing_key())
    assert not {"d", "p", "q", "dp", "dq", "qi"} & set(jwk)


def test_kid_is_stable_for_one_key_and_differs_between_keys():
    from app.auth.group_sources import okta_keys

    first, second = okta_keys.generate_signing_key(), okta_keys.generate_signing_key()
    assert okta_keys.public_jwk(first)["kid"] == okta_keys.public_jwk(first)["kid"]
    assert okta_keys.public_jwk(first)["kid"] != okta_keys.public_jwk(second)["kid"]


def test_thumbprint_matches_rfc7638_example():
    from app.auth.group_sources import okta_keys

    jwk = {
        "kty": "RSA",
        "n": "0vx7agoebGcQSuuPiLJXZptN9nndrQmbXEps2aiAFbWhM78LhWx4cbbfAAtVT86zwu1RK7aPFFxuhDR1L6tSoc_BJECPebWKRXjBZCiFV4n3oknjhMstn64tZ_2W-5JsGY4Hc5n9yBXArwl93lqt7_RN5w6Cf0h4QyQ5v-65YGjQR0_FDW2QvzqY368QQMicAtaSqzs8KJZgnYb9c7d0zgdAZHzu6qMQvRL5hajrn1n91CbOpbISD08qNLyrdkt-bFTWhAI4vMQFh6WeZu0fM4lFd2NcRwr3XPksINHaQ-G_xBniIqbw0Ls1jF44-csFCur-kEgU8awapJzKnqDKgw",
        "e": "AQAB",
    }
    assert okta_keys.thumbprint(jwk) == "NzbLsXh8uDCcd-6MNwXF4W_7noWXFZAfHkxZsRGC9Xs"
