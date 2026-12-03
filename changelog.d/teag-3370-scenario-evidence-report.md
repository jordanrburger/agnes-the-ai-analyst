### Internal
- **The pre-push gate and the PR evidence CI job report the scenario evidence a change needs.** They list
  the surfaces the diff reaches (by path and by what the added changelog or user-doc lines name) and check
  that the description shows the main scenario run on the last commit with its observed result; a report
  only, it never blocks.
