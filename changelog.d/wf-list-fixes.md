### Fixed
- **Workflow schedules written as minute lists or hour steps read in words.** `0,15,30,45 * * * *` reads "every 15 minutes" and `0 */2 * * *` "every 2 hours", on the workflow cards and in the workflow page header. Raw cron shows only when there are no plain words for it.
- **A card's Last run keeps the status and the time together.** A failed run reads "Failed" with the time under it, instead of "Failed ·" with the time on the next line.
