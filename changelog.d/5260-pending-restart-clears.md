### Fixed
- **Admin → Instance settings no longer leaves the other restart targets unrequested when one of them is still in its cooldown.** Restart now asks for every target and, if any was requested less than 2 minutes ago, says so and when to retry instead of stopping at the first refusal; a restart request for one worker lane no longer counts as restarting every worker.
