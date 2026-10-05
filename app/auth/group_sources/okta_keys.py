from __future__ import annotations

import base64
import hashlib
import json

from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    NoEncryption,
    PrivateFormat,
    load_pem_private_key,
)
from jwt.algorithms import RSAAlgorithm


def generate_signing_key() -> str:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()).decode()


def thumbprint(jwk: dict) -> str:
    canonical = json.dumps({"e": jwk["e"], "kty": jwk["kty"], "n": jwk["n"]}, separators=(",", ":"), sort_keys=True)
    return base64.urlsafe_b64encode(hashlib.sha256(canonical.encode()).digest()).rstrip(b"=").decode()


def public_jwk(signing_key_pem: str) -> dict:
    key = load_pem_private_key(signing_key_pem.encode(), password=None)
    full = json.loads(RSAAlgorithm.to_jwk(key.public_key()))
    jwk = {"kty": full["kty"], "n": full["n"], "e": full["e"]}
    return {**jwk, "kid": thumbprint(jwk), "use": "sig", "alg": "RS256"}
