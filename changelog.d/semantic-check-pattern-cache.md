### Fixed
- **Queries spend less time on the semantic-layer check on instances with large semantic models.** The check that runs after every query no longer rebuilds its name patterns on each call: with about 1,900 model names it took about 174 ms per query and held up other queries running at the same time; once a name has been seen, it now takes about 4 ms.
