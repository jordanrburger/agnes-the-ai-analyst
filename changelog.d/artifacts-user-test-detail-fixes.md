### Fixed
- **Artifact comments say who sees what.** When comments are not visible to
  everyone, a Commenter sees a notice "Only Editors see every comment here; you
  see your own." instead of an intro claiming the list holds everyone's
  comments. A reader who may not comment is told so (or that a final or
  trashed artifact takes no new comments), and an Editor is reminded when
  comments are private to their authors.
- **Restoring from the trash is a visible action.** Each row in the Trash
  filter of the artifacts list has a Restore button for whoever may restore it;
  the row leaves the Trash view with a confirmation. On a trashed artifact's
  page, "Restore from trash" is a labelled header button instead of an entry
  hidden in the overflow menu.
- **An agent watch that cannot run says so.** With chat turned off on the
  instance, an agent channel's delivery is recorded as skipped with the reason
  ("agents cannot run on this instance: chat is turned off") instead of
  queueing a run nothing will ever pick up while the channel read
  "dispatched"; the channel's Test button reports the same. My watches shows
  each agent channel's last run — waiting, answered or failed with its error —
  and links the conversation holding the agent's answer.
- **Artifact detail sections are flat panels again.** Every panel after the
  first had lost its top border, which made the cards look raised with a heavy
  bottom edge. A mouse click on a section title no longer leaves a focus
  rectangle round the whole row; keyboard focus still shows the ring.

### Added
- **Expand all / Collapse all on the artifact detail page** — one control
  above the sections opens or folds every section at once, remembered per
  section exactly as a click on its title is.
