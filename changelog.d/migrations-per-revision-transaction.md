### Internal
- Alembic now commits each revision in its own transaction, so a deploy that
  applies many revisions at once no longer fails when one revision leaves
  deferred constraint checks pending for a later one; a failed run stops at
  the last committed revision and the next run continues from there.
