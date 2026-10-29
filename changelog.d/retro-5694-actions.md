### Fixed
- Workflow actions: an approver agent that is paused or no longer ready can no longer approve a Slack, Linear or artifact action.
- Workflow actions: a Slack or Linear write that waited in the queue is not sent if its permission was removed in the meantime.
- Workflow actions: a published artifact version is no longer lost from the step result when the confirmation was lost; the result is restored without publishing again.
- Workflow actions: pausing a workflow right before an action is sent now holds the action until it is resumed instead of failing the run.
- Workflow actions: a Linear answer that is an error or not understood is now reported as a failed read instead of an empty list.
- Workflow actions: a Jira issue is no longer created after its permission was removed while the call waited, and pausing the workflow right before the send holds the action instead of failing the run.
- Workflow actions: an approval is no longer used once the approver agent was paused or made not ready before the action is sent, and a queued Slack, Linear or Jira action is now re-validated in full (including data-read disclosure) right before it is sent. A queued action that is refused at that point is held and retried later instead of being recorded as an uncertain send. A confirmed artifact version is also restored after its target artifact was deleted.
- Workflow actions: a queued action is also held when its approver agent's instructions were edited after the workflow was activated, and a planned action whose action type was switched off waits for it to come back instead of failing the run.
