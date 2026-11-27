### Fixed
- **The workflow diagram no longer jumps while you edit it.** The diagram
  stays where it is on the screen when the edit bar and its notes appear or
  change and when the step panel closes, and the first character you type as
  a first change no longer redraws the diagram and takes the cursor out of
  the field.
- **A step you have just added is not marked with problems before you touch
  it.** Its missing fields are marked once you change them or choose **Save
  as a new version**, which then saves nothing and says how many problems the
  new steps still have. A missing value reads "Pick or fill this in: the step cannot
  run without it." once per field, and a field with nothing to pick says what
  to do ("This workflow has no connection yet. Choose Add a binding… to add
  one.").
- **An agent step's Output fields no longer says the answer is one text
  field.** An agent step needs at least one output field, and the panel and
  the check now say the same.
- **Undo takes back an added or replaced step in one go**, together with the
  action it was given.
- **Action cards read the same on an older version as on the newest, and for
  a reader as for an editor** ("Artifacts · Publish a new version of an
  artifact"), not the action's id. An action that is switched off on the
  instance still shows its id.
- **Used values show an artifact or a collection by its title**, on the
  Settings tab and in Workflow settings, with the id when you point at it.
  Workflow settings labels the short name of the definition **Name in the
  YAML**, so it no longer reads as the workflow's name.
- **Start over in the workflow designer shows only that the conversation is
  being cleared**, not the command behind it.
- **Asking the workflow designer for the name a workflow already has changes
  nothing**, and for your own workflow that is shared with nobody it asks for
  no confirmation either. After a saved rename the name at the top of the
  workflow's page follows without a reload.
- **The workflow designer names the Versions tab** where it used to send
  people to a Readiness or Definition tab.
- **The workflow designer asks for an approval with Approve and Reject.** A
  person step it adds for "ask me to approve it" answers with a yes or no and
  an optional note instead of a text field.
- **The workflow designer's edits are refused less often.** It is now told
  the kinds of step it can add, how to name a new step and how to say where
  it goes, which most of its refused edits were about.
