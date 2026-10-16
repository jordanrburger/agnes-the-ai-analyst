### Internal
- A merge-queue entry is now ejected on the first failure of any blocking job, not only the test shards: the web static checks, the web unit tests, the lock check and the Docker build cancel the run as soon as they fail, and the Docker build has a 20-minute limit instead of GitHub's six-hour default.
