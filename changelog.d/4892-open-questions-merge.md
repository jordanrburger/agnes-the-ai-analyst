### Added
- **Open knowledge questions are grouped: one row per question, however it was worded.** The Open questions
  list on Improvement shows one row for each group of paraphrased questions, with the people and
  conversations behind all of them counted together. Opening a row shows every wording in full, the
  group's owning domain and who has decision rights on it. Answering, dismissing or deciding a group closes
  every wording in it, and a later wording joins the closed question instead of opening a new row,
  unless someone asks it after the answer. Admins can split a wrongly grouped wording out, select several
  rows and merge them into one question, and set the group's domain, which a decision request filed from
  it starts with. Where no Conversation Topics exist to group by, questions worded alike are
  suggested for merging (marked "similar", merged with one click, never automatically). New endpoints `POST /api/memory/open-questions/merge`,
  `PUT`/`DELETE /api/memory/open-questions/{question_id}/split` and
  `PUT /api/memory/open-questions/{question_id}/domain`, and CLI `agnes admin memory questions merge`,
  `split` and `domain`.

### Changed
- `GET /api/memory/open-questions` lists one row per group of paraphrased questions instead of one per
  wording, with each wording under `wordings` and the group's `domain`; the Inbox's open-questions count
  counts groups. Postgres-only, with migration `0363_memory_open_question_groups`.
