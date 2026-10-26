import base64
import hashlib
import secrets
from urllib.parse import parse_qs, urlparse


def new_pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def start_body(challenge: str, *, port: int = 54321, state: str = "s" * 24) -> dict:
    return {"port": port, "state": state, "code_challenge": challenge, "code_challenge_method": "S256"}


def loopback_query(redirect_url: str) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(urlparse(redirect_url).query).items()}
