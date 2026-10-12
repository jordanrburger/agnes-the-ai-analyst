### Fixed
- `/api/health` no longer re-parses every Alembic migration script on each probe; the script directory is built once per process and only the `alembic_version` read stays live, which removes a GIL-holding ~90 ms stall that piled up under concurrent health probes.
