### Fixed

- A chat answer no longer shows artifact identifiers the answer did not read: an `artifact:` line the model wrote is shown only after it resolves for the reader, on the live frame as on a reload, and is dropped otherwise (#2983, follow-up to #3017).
- Deriving an answer's artifact sources can no longer break a conversation: a parsing failure (an `agnes artifact` with no arguments, for example) costs that answer its artifact chips and is logged, while the answer and the transcript are still delivered.
- The "Artifacts in this conversation" strip clears when the last artifact use leaves the window instead of keeping a stale list until reload.
- `agnes artifact query` run from a chat keeps its "data as of" time in the source chip whichever stream the runner reports it on; the artifact personas cite `title (vN)` as text when the instance has no reader host.
