### Fixed
- **Conversation analysis and memory decisions no longer stop mid-thought or start calls they cannot finish.**
  Claude 5 models think before they answer, and the thinking counts against the output limit. On long
  conversations the analysis reply often ran past its 4,800-token limit, and a memory improvement decision past
  its 1,500-token limit; each such call was paid, thrown away and run again with a larger limit, and the retry
  often ran out of time. The first call now gets the limit the retry used to get: 9,600 and 6,000 tokens. Only
  the tokens the model writes are billed. Analysis and memory improvement runs also no longer start a model call
  with less than 30 seconds of their run left, so the run's end does not cut it off; the conversation is analysed
  at the start of the next run. These failures delayed analysis and corrections and showed as failed calls in
  the LLM usage views.
