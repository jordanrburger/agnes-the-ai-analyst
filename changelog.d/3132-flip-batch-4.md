### Changed

- `/me/activity` and `/admin/adoption` are now served by the React app; the previous pages stay reachable at `/_legacy/me/activity` and `/_legacy/admin/adoption`. The activity page keeps every section of the previous page, and changing the period, metric or view no longer reloads the page or jumps back to the top.
- `/admin/store` shows its moderation areas as link cards, with the number of submissions waiting for review on the review queue card.
