"""The destinations a URL rendered on an Agnes page must never become a link
to, in one place.

There are two independent implementations of the rule — ``safeUrl`` in
``app/web/static/js/issue_markdown.js`` and ``_page_url`` in
``app/api/issues.py`` — because one runs in the browser and one at the write
boundary, and no definition can be shared across that line. What CAN be
shared is the corpus they are both judged against: with a list per test
module, a spelling added to one mirror stays green on the other, which is the
drift the pair exists to prevent. Add a new spelling here and every caller
inherits it.
"""

from __future__ import annotations

#: Refused: a scheme that is not http, https or mailto, however it is spelled.
#: The control character and the leading spaces are the interesting entries —
#: a browser ignores both when it resolves a scheme, so a naive prefix test on
#: the raw string calls them harmless and the link still navigates.
#:
#: The last four leave the instance for a host the author picked with no
#: scheme on the page to judge it by. A backslash counts as a slash: for a
#: special scheme the URL parser's relative-slash state treats ``\`` exactly
#: like ``/``, so each of them resolves to ``https://evil.example.com/``.
UNSAFE_DESTINATIONS = (
    "javascript:alert(1)",
    "JaVaScRiPt:alert(1)",
    "java\u0001script:alert(1)",
    "  javascript:alert(1)",
    "data:text/html;base64,PHNjcmlwdD4=",
    "vbscript:msgbox(1)",
    "//evil.example.com/landing",
    "/\\evil.example.com/landing",
    "\\\\evil.example.com/landing",
    "\\/evil.example.com/landing",
)
