### Internal
- The "Pull Docker Hub images while logged in" steps in `ci.yml` and
  `release.yml` retry each pull up to four times with a growing pause, so a
  dropped connection to Docker Hub's CDN no longer cancels the whole run and
  ejects the merge-queue group.
