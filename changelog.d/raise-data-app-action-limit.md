### Changed
- **A hosted data app can declare any number of actions** in `agnes-config/views.json` (the limit was 20), so an app with many read and write actions for its agents is no longer refused when you sync agent access. The file stays capped at 256 KiB; views, UI targets, tabs and headers keep their limits.
