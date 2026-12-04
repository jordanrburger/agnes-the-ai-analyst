### Internal
- **A prototype can be shared as one private artifact link, when its author agrees.** A `/prototype` round ends with
  the running local instance and its captures; at the end of the first round the agent asks once whether to save the
  prototype as a private artifact on dev. On yes, `scripts/dev/prototype_artifact.py publish --profile dev` records the
  screens the prototype is about from the local demo world (`--whole-app` for all of it), builds the branch's real
  React app into one document that opens with what changed, where to look and what is simulated (with a CS/EN switch
  when described in both), then runs the prototype in a window that expands to the whole reader, replaying the
  recording inside the reader's sandbox (unrecorded reads marked Not recorded, writes marked Simulated and never
  sent). Later rounds add versions to the same artifact without asking, so the link stays the same; on no, nothing is
  published and the agent does not ask again (`scripts/dev/ui_flow.py artifact declined`). When an artifact exists,
  `comments` lists readers' comments at the start of a round and `answer` replies on and resolves the ones worked in.
  It refuses any source but the seeded local demo instance and any document that carries a credential or an address
  outside the demo world.
