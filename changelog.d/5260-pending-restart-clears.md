### Fixed
- **Admin → Instance settings no longer lists a saved change as pending after the API itself restarted.** A section that restarts several processes (for example chat: API and gateway) now counts the freshly started API as applied and waits only for the other processes' restart acknowledgements.
