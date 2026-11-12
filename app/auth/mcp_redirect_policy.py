from urllib.parse import urlsplit

from app.instance_config import get_mcp_oauth_redirect_uri_allowlist


def is_loopback_host(host: str) -> bool:
    return host.lower() in ("127.0.0.1", "::1", "localhost")


def has_ambiguous_path(path: str) -> bool:
    lowered = path.lower()
    if "%2e" in lowered or "%2f" in lowered or "%5c" in lowered:
        return True
    return any(segment in (".", "..") for segment in path.split("/"))


def mcp_redirect_uri_allowed_by_allowlist(uri: str, allowlist: list[str]) -> bool:
    try:
        if "#" in uri or "\\" in uri or any(ord(char) <= 32 for char in uri):
            return False
        target = urlsplit(uri)
        host = target.hostname or ""
        port = target.port
        if "@" in target.netloc or not target.scheme or target.scheme in ("javascript", "data", "file"):
            return False
        if target.scheme in ("http", "https"):
            if not host:
                return False
            if is_loopback_host(host):
                return True
        defaults = {"https": 443, "http": 80}
        for entry in allowlist:
            try:
                allowed = urlsplit(entry)
                allowed_port = allowed.port
                if allowed.fragment or "@" in allowed.netloc:
                    continue
                if target.scheme != allowed.scheme or host.lower() != (allowed.hostname or "").lower():
                    continue
                if allowed.query and target.query != allowed.query:
                    continue
                if (port if port is not None else defaults.get(target.scheme)) != (
                    allowed_port if allowed_port is not None else defaults.get(allowed.scheme)
                ):
                    continue
                if target.path == allowed.path:
                    return True
                if (
                    allowed.path.endswith("/")
                    and target.path.startswith(allowed.path)
                    and not has_ambiguous_path(target.path)
                ):
                    return True
                if allowed.path == "" and target.path == "/":
                    return True
            except ValueError:
                continue
        return False
    except ValueError:
        return False


def mcp_redirect_uri_allowed(uri: str) -> bool:
    return mcp_redirect_uri_allowed_by_allowlist(uri, get_mcp_oauth_redirect_uri_allowlist())
