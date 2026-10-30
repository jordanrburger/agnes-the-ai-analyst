### Fixed

- The ops tables and the ops export show a Vertex model id with its snapshot suffix (`name@YYYYMMDD`) as it is, instead of folding it into `other`. A model name that has anything else after an `@` is still `other`, so no e-mail address can pass the label filter.
