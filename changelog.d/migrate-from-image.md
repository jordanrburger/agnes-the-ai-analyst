### Changed
- The compose `migrate` one-shot now runs `python -m app.db_migrate`, a command shipped in the image, instead of `alembic upgrade head`; which Alembic target is applied is decided by the image, so a stale compose file on a VM cannot pin it. Operator scripts and runbooks use that command or `alembic upgrade heads`.
