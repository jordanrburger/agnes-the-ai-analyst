# Chat protocol fixtures

Files **without** a `handauthored_` prefix are byte-for-byte copies of
`tests/fixtures/chat_jsonl/*.jsonl` — real recorded `agnes chat --jsonl`
transcripts. `ChatRecordsTests.testBundledGoldensAreByteIdenticalToTheRepoFixtures`
fails if a copy drifts or a repo golden is added without being copied here.

Files **with** the `handauthored_` prefix are written by hand, because the
Python harness that produced the recorded ones is not reachable from a Swift
test. They exist to cover `SESSION` history shapes the recorded goldens never
exercise (all eight resume with `messages: []`). Keep them minimal and keep
their record shapes identical to `docs/cli-chat-jsonl.md`.
