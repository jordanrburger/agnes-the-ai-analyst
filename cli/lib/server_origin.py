from urllib.parse import urlsplit

_DEFAULT_PORTS = {"http": 80, "https": 443}
_LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}


def canonical_server_url(raw: str) -> str:
    try:
        parts = urlsplit(raw.strip())
    except ValueError:
        return raw.strip()
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    if ":" in host:
        host = f"[{host}]"
    try:
        port = parts.port
    except ValueError:
        port = None
    netloc = host if port is None or port == _DEFAULT_PORTS.get(scheme) else f"{host}:{port}"
    return f"{scheme}://{netloc}{parts.path.rstrip('/')}"


def validate_login_server(raw: str) -> str:
    value = raw.strip()
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError as exc:
        raise ValueError(f"{raw!r} is not a valid server address") from exc
    if port == 0:
        raise ValueError(f"{raw!r} is not a valid server address")
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    if scheme not in ("http", "https") or not host:
        raise ValueError("the server address must look like https://<your-agnes-host>")
    if parts.username is not None or parts.password is not None:
        raise ValueError("the server address must not contain a username or password")
    if parts.query or parts.fragment or "?" in value or "#" in value:
        raise ValueError("the server address must not contain a query or fragment")
    if scheme == "http" and host not in _LOOPBACK_HOSTS:
        raise ValueError("the server address must use https (http is accepted only for localhost)")
    return canonical_server_url(value)
