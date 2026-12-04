### Changed
- Counting the documents that mention a word or phrase (`count_mentions`) is on by default on every instance; set `features.collections_mention_count: false` to turn it off. On a very large corpus, a very common word or a phrase of common words can reach the 10 second limit and answer `incomplete` without a number.
