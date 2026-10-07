### Fixed

- Opening the How it works page, or running `agnes init` / `agnes update`, no longer slows every other request on an instance with large marketplaces: the skill listing and the connector manifest are now built off the request loop.
