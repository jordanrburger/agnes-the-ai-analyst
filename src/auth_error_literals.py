"""The one 401 ``detail`` literal that means "no credential arrived at all".

Shared by the server (``app/auth/dependencies.py``, where ``get_current_user``
raises it when no ``Authorization`` header — or an unparseable one — was
sent) and the CLI (``cli/auth_errors.py``, which string-matches it to split
the two credential-failure codes from spec §5.2: ``not_signed_in`` vs
``credential_expired``). Defined once, in ``src/`` so neither side reaches
into the other's package, so the two classifications cannot drift apart —
mirrors the ``src/query_error_hints.py`` pattern used for the same reason.
"""

from __future__ import annotations

MISSING_AUTH_HEADER_DETAIL = "Missing or invalid Authorization header"
