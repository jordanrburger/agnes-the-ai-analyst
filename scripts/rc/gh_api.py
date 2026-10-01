"""A minimal read-only GitHub REST client for the nightly RC chain's scripts.

Standard library only: the clock gate runs on the runner's system Python before anything is
installed. The token travels only in the Authorization header; no error message carries it,
and no response body is printed.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import Any

PER_PAGE = 100


class GitHubError(Exception):
    """GitHub could not be read, or answered something this client cannot use."""


class GitHubStatusError(GitHubError):
    def __init__(self, status: int, path: str) -> None:
        super().__init__(f"GitHub answered {status} for {path}")
        self.status = status
        self.path = path


Opener = Callable[[urllib.request.Request, float], Any]


def _open(request: urllib.request.Request, timeout_s: float) -> Any:
    return urllib.request.urlopen(request, timeout=timeout_s)


class GitHub:
    def __init__(self, api_url: str, token: str, timeout_s: float, opener: Opener = _open) -> None:
        if not api_url.startswith("https://"):
            raise GitHubError("the GitHub API URL must be an https:// URL")
        if not token:
            raise GitHubError("no GitHub token was given")
        if timeout_s <= 0:
            raise GitHubError("the GitHub request timeout must be positive")
        self._api = api_url.rstrip("/")
        self._token = token
        self._timeout_s = timeout_s
        self._open = opener

    def get(self, path: str, params: dict[str, str | int] | None = None) -> dict[str, Any]:
        query = f"?{urllib.parse.urlencode(params)}" if params else ""
        request = urllib.request.Request(
            f"{self._api}{path}{query}",
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": f"Bearer {self._token}",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )
        try:
            with self._open(request, self._timeout_s) as response:
                data = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise GitHubStatusError(exc.code, path) from None
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            raise GitHubError(f"GitHub could not be read for {path} ({type(exc).__name__})") from None
        if not isinstance(data, dict):
            raise GitHubError(f"GitHub answered a non-object for {path}")
        return data

    def pages(self, path: str, key: str, params: dict[str, str | int]) -> list[dict[str, Any]]:
        """Every item of a paginated list endpoint whose items sit under `key`."""
        items: list[dict[str, Any]] = []
        page = 1
        while True:
            data = self.get(path, {**params, "per_page": PER_PAGE, "page": page})
            batch = data.get(key)
            if not isinstance(batch, list):
                raise GitHubError(f"GitHub answered no {key!r} list for {path}")
            items.extend(batch)
            if len(batch) < PER_PAGE:
                return items
            page += 1
