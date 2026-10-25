### Fixed

- **Saving an agent as a template, or creating agents with one name, several times at once now creates each one under the next free name** (`-2`, `-3`, ...) instead of refusing most of the parallel requests with `409 conflict_owner_name` or `409 slug_taken`. Two Library uploads that race for the same name now get a clean `409 conflict_owner_name` instead of a server error.
