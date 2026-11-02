### Fixed

- The ops tables and the ops export show a Vertex model id with its snapshot suffix (`claude-...@YYYYMMDD`) as it is in the model columns, instead of folding it into `other`. Only a Claude model id (`claude-haiku-4-5`, `claude-3-5-sonnet`, ...) that ends in `@` and eight digits is kept, and only in the model columns; every other text column and any other `@` is `other`, so no e-mail address passes the label filter. Rows exported before the upgrade keep `other` until the days are re-sent: run `agnes admin ops-export run --days 90` once after upgrading.
