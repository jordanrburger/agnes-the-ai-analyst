### Fixed
- **Brain Score: a set opens with a quarter of the database reads.** Opening a set (the page,
  `GET /api/admin/brain-score/sets/{id}` and `agnes brain-score questions edit`, which reads the
  set first) checked access to each question's certified query on its own, reading the whole
  table catalogue once per question, and loaded the set's questions, people and expected answers
  twice. It now checks every certified query in one pass and reads the table catalogue only for a
  caller whose table access is limited, so a set of 25 questions and 4 people takes 25 reads
  instead of 102. Every other certified query check made by an admin skips that catalogue read too.
