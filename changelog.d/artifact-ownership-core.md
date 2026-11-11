### Changed

- An admin can no longer transfer the ownership of an artifact that is in the bin (`409 artifact_trashed`); restore it first. A transfer to a new owner also removes the assistant content-editing grants the previous owner gave, because they stopped working with the transfer and would have come back if the artifact ever returned to that person.

### Internal

- Artifact ownership transfers (admin transfer and workflow handover) run through one shared core in `src/artifacts/ownership.py`, which also prepares the table for owner-initiated ownership offers.
