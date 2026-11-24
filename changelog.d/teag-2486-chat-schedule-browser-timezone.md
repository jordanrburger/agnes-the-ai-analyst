### Added

- A schedule set from the web chat for a person who never chose a time zone now uses the browser's time zone instead of the instance default, for that schedule only, without saving it to their settings. A schedule set in a zone other than the person's own keeps that zone, so the card reads "Mondays at 09:00 Europe/Prague" and the time holds across daylight-saving changes. Behind the `chat_schedule_browser_timezone` switch, off by default (TEAG-2486).
