### Changed
- Counting the documents that mention a word or phrase (`count_mentions`) is off by default again; set `features.collections_mention_count: true` to turn it on. On a very large corpus a common word or phrase can run out of its 10 second limit.
