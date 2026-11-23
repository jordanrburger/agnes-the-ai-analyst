### Fixed
- **Conversation analysis and memory decisions are cut off mid-thought less often, and analysis starts fewer calls
  it cannot finish.** Claude 5 models think before they answer, and the thinking counts against the output limit.
  On long conversations the analysis reply often ran past its 4,800-token limit, and a memory improvement decision
  past its 1,500-token limit; each such call was paid, thrown away and run again with a larger limit, and the
  retry often ran out of time. The limits are now 8,000 and 6,000 tokens. Only the tokens the model writes are
  billed. Conversation analysis also no longer starts a model call with less than 30 seconds of its run left;
  the conversation waits for the next run instead. A call that does start can still run out of time on a very
  long reply. These failures delayed analysis and corrections and showed as failed calls in the LLM usage views.
