### Internal
- **The weekly selection-recall message takes its colour from the selector pull requests use.** With
  `PR_SELECTION=coverage` it is red when the pull-request lane (the coverage selection with hot scopes sampled, as a
  pull request runs it) missed a real defect, or when any run with a real defect could not be evaluated. The impacted lane's numbers and misses are still listed, but they no longer turn the report red
  for good.
