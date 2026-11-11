import { apiErrorCode, humanError } from '../../api/errorMessages'

const MESSAGES: Record<string, string> = {
  transfer_pending:
    'This artifact already has an ownership offer waiting for an answer. Cancel it first to make a new one.',
  transfer_closed:
    'This offer is no longer open: it was already answered, cancelled or replaced. Reload to see where things stand.',
  use_workflow_handover:
    'This artifact is a workflow. Hand it over from the workflow page instead.',
  artifact_trashed: 'This artifact is in the bin. Restore it before moving ownership.',
  invalid_transfer_target: 'That person cannot take over this artifact. Pick someone else.',
  message_too_long: 'Keep the message to 1000 characters or fewer.',
  invalid_content: 'The offer could not be sent. Check the person you picked and try again.',
  quota_exceeded:
    'The new owner has reached their limit of artifacts, so ownership cannot move yet. An admin can raise the limit.',
  insufficient_level: 'Only the owner can hand this artifact over.',
  audience_exceeded:
    'Ownership cannot move right now: the account that serves this artifact’s live data does not cover everyone who would then reach it. Ask the current owner or an admin.',
}

export function transferError(error: unknown): string {
  const code = apiErrorCode(error)
  return (code && MESSAGES[code]) || humanError(error)
}

export function isClosed(error: unknown): boolean {
  return apiErrorCode(error) === 'transfer_closed'
}
