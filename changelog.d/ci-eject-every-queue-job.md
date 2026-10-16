### Internal
- A merge-queue entry is now ejected on the first failure of the web static checks, the web unit tests, the lock check and the Docker build, as it already was for the test shards, instead of waiting for every shard to finish; the Docker build also gets a 20-minute limit instead of GitHub's six-hour default.
