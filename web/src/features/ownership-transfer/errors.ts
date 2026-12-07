import { apiErrorCode, humanError } from '../../api/errorMessages'

const MESSAGES: Record<string, string> = {
  transfer_pending:
    'This artifact already has an ownership offer waiting for an answer. Cancel it first to make a new one.',
  transfer_closed: 'This offer was already answered, cancelled or replaced.',
  use_workflow_handover:
    'This artifact is a workflow. Hand it over from the workflow page instead.',
  artifact_trashed: 'This artifact is in the trash. Restore it from the trash first.',
  invalid_transfer_target: 'That person cannot take over this artifact. Pick someone else.',
  message_too_long: 'Keep the message to 1000 characters or fewer.',
  invalid_content: 'The offer could not be sent. Check the person you picked and try again.',
  quota_exceeded: 'You have sent the most ownership offers allowed for today. Try again tomorrow.',
  insufficient_level: 'Only the owner can hand this artifact over.',
  only_owner_can_offer: 'Only the owner can hand this app over.',
  transfer_needs_confirmation:
    'This app reads data with its owner’s access. Confirm that it will read what the new owner can reach.',
  linked_app_has_no_owner_to_transfer: 'An external app has no owner to hand over.',
  data_app_trashed: 'This app is in the trash. Restore it first.',
  credential_revocation_failed:
    'The old credentials could not be revoked, so nothing changed. Try again in a moment.',
  operation_in_progress: 'The app is busy with another operation. Try again in a moment.',
  audience_exceeded:
    'The live data on this artifact is set up for a narrower audience. Ask the owner, or an admin, to change who the live data reaches.',
}

export function transferError(error: unknown): string {
  const code = apiErrorCode(error)
  return (code && MESSAGES[code]) || humanError(error)
}

export function isClosed(error: unknown): boolean {
  return apiErrorCode(error) === 'transfer_closed'
}
