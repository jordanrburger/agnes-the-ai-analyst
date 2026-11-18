### Added
- **A person a workflow asks to lend their agent or connection is told, and can lend it from a page.** With
  workflows on, when the owner checks readiness or tries to activate and a lender has not agreed yet, that person
  gets one inbox item, "<owner> asks you to lend your agent …", that opens `/workflow-consents/<workflow>`. The page
  needs no access to the workflow: it shows the workflow's name and owner, what is asked (the agent or connection,
  the steps that use it, the operations), what lending means, and **Lend** and **Withdraw**. Readiness names the
  page in its fix. `agnes workflow consent asked` and the MCP tool `workflow_consent_request` show the same. See
  [Workflows](/documentation/workflows).

### Fixed
- **Workflow notices name the workflow and open it.** The lender's "Your agent was copied into …" names the
  workflow and who activated it; "A consent on … changed" says who lent or withdrew what. Both, and the notices to
  a lender, open the workflow page or the lending page instead of the plain artifact view.
- **A run of a workflow paused because a consent was withdrawn says so.** Starting it answered "the activation is
  not active at the current authority epoch"; it now says the workflow is paused because someone withdrew a consent,
  and what to do. Readiness uses the same words for every pause.
- **Readiness of a workflow that borrows an agent shows only the missing loan.** It no longer also says "no agent …
  exists for this owner" for an approver agent that belongs to the lender.
- **The workflow run page is clearer.** Step rows are named by their visible label ("Publish · round 1") for screen
  readers; a step of a round that was sent back for rework shows as Stopped, is not counted as failed and offers no
  **Run from this step**; a cancelled run no longer shows the bare word "cancelled" as its problem; Activity lists a data query as "Data read"
  and starts a fork or rework block before the steps inside it. `$rework.iteration` is now the round number the page
  shows, 1 in the first round.
- **Clearer workflow errors.** An agent step that cannot reach the apps-runner sidecar fails with the readiness
  reason instead of a raw `Errno`; a recipient list over its cap fails with a plain sentence.
- **Small workflow fixes.** A person step's inbox item names the workflow; a form submitter who cannot open the
  workflow no longer gets a "Back to the workflow" link that led to "not found"; **Run now** stays hidden until a
  new owner activates the workflow again and is disabled, saying why, when the page could not check how the
  workflow starts; the webhook start's "last 24 hours" line says what it counts (calls with a bad signature are in
  the audit log, not in the count).
