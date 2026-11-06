### Fixed

- Listing marketplaces in the admin API no longer blocks the server: `GET /api/marketplaces` and the plugin list, delete, enable and disable routes run their database work off the event loop, and the token provenance lookup reads only marketplace create and update entries of the audit log. Before, one slow listing could stall every other request handled by the same worker for minutes.
