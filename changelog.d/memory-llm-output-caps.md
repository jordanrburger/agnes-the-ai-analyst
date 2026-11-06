### Fixed
- **Corporate memory no longer cuts off one in four of its improvement decisions.** The decision on a memory
  signal, the merge of several proposals and the grading of a memory check each had an output limit (700, 500
  and 400 tokens) that the model often ran past, so about one improvement decision call in four ended truncated
  and was retried with a doubled limit. No decision was lost, but every truncation cost an extra model call and
  showed as a failed call in the LLM usage views. The limits are now 1,500, 1,000 and 800 tokens.
