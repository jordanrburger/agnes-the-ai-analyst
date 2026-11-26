"""Which registered table a profile computed from a parquet named ``name`` belongs to.

A parquet is named after ``table_registry.name``, which carries no unique
constraint, so a name is an owner only when exactly one registry row has it.
"""

from __future__ import annotations

from src.repositories import table_registry_repo


def profile_owner_ids_by_name() -> dict[str, str]:
    owners: dict[str, str] = {}
    shared: set[str] = set()
    for table_id, name in table_registry_repo().list_name_index():
        if not name or name in shared:
            continue
        if name in owners:
            del owners[name]
            shared.add(name)
            continue
        owners[name] = table_id
    return owners
