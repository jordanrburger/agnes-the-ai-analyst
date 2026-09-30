### Internal
- CI now warns, without blocking, on three agent rules in a pull request's added lines: code comments, a new cloud-provider SDK or metadata-server dependency outside `connectors/`, and a new environment-variable read of a setting or secret. `scripts/verify_syncmap.py --agent-rules` runs the same checks locally. New Alembic revisions no longer start with a template comment.
