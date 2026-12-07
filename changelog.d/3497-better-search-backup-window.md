### Changed
- The search setup page now says to turn `better_search` on only while no database dump runs, because the one-time conversion of the artifact index waits for a lock and blocks reads of that table until the dump ends.
