### Internal
- **The evaluator measures the answer card format.** A change check over cases with a `figure:` reports, per arm, how many
  number answers carry a parseable `kpi` and `period` card whose value leads the first sentence, how many match the
  expected figure, how many other answers wrongly get a card, and whether the pass rate held. The card lines are parsed by
  `app/chat/answer_card.py`, which the chat does not use yet.
