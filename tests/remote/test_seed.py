from __future__ import annotations

import pytest

from tests.remote._client import brief, json_or_none
from tests.remote._seed import CATALOG_V2_PATH, INVITED_PERSONAS

pytestmark = pytest.mark.remote


def test_every_persona_is_seeded_with_a_pat(personas):
    assert set(personas) == set(INVITED_PERSONAS), f"SEED: personas {sorted(personas)} != {sorted(INVITED_PERSONAS)}"
    missing = sorted(key for key, persona in personas.items() if not persona.pat)
    assert not missing, f"SEED: personas without a PAT: {missing}"


def test_every_seeded_table_is_in_the_admin_catalog(admin, seeded_tables):
    response = admin.get(CATALOG_V2_PATH)
    assert response.status_code == 200, f"SEED: the admin catalog must answer 200; {brief(response)}"
    listed = {str(t.get("id")) for t in (json_or_none(response) or {}).get("tables") or [] if isinstance(t, dict)}
    missing = sorted(label for label, table_id in seeded_tables.by_label().items() if table_id not in listed)
    assert not missing, f"SEED: seeded tables missing from {CATALOG_V2_PATH}: {missing}"
