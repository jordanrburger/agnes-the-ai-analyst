### Internal
- kai-agent local-dev stub: two new scenarios, `longanswer` (thirty headed
  sections, well past the answer-body collapse threshold) and `manysteps`
  (twenty-two consecutive tool calls), for manually re-verifying that a long
  answer's "Show more" toggle reaches the end and that a long tool-call run
  folds into one collapsed group instead of burying the answer.
