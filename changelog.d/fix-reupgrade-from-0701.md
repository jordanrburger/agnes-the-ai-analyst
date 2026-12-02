### Fixed

- An instance that was on a build at migration 0701_app_menu_sections upgrades again. The lifted migration chain replays 0693 to 0696 on such a database, and those two steps now accept the view and table they already made.
