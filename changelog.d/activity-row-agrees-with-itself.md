### Fixed

- Opening a schedule on `/agents/schedules` no longer says "This schedule hasn't run yet" under a row whose own Last run column just said it succeeded. The collapsed row and the opened body are two separate reads; when the history comes back empty the page now distinguishes "nothing has run" from "we could not read what ran", instead of asserting the more alarming one and leaving the reader with no way to tell which half to believe.
