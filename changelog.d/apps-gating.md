### Fixed

- With Artifacts on and data apps off, `/apps` no longer opens an Artifacts list filtered to an "App" kind that can never match: it shows the standard "Apps aren't turned on here" page, and the Artifacts list drops the Kind filter (and ignores a leftover `kind=App` link) when apps are off. With data apps on, search (⌘K) now lists an Apps page, and the data-apps guide links to `/apps`, which lands on the right list whether Artifacts is on or off.
