import { channelErrorCode } from '../../channels/errors'

const ERRORS: Record<string, string> = {
  collaborative_sessions_disabled: 'Collaborative Sessions are not turned on here.',
  guard_rails_required: 'Write your guard rails first.',
  post_to_main_needs_member:
    'Only you can carry your view into the main session, from your own message.',
  artifact_access_not_revoked:
    "Editor access to the session's artifact could not be removed, so nothing changed. Try again.",
  guard_rails_too_long: 'Your guard rails are too long. Keep them under 10,000 characters.',
  guard_rails_contains_secret:
    'Your guard rails look like they contain a password or key. Remove it.',
  contribution_consent_required: 'Confirm that you agree to lend what you picked.',
  invitee_not_found: 'Nobody with that email or id has an account here.',
  invitee_lacks_chat: 'One of the people you invited cannot use chat here.',
  invitee_is_you: 'You are already in the session.',
  too_many_invitees: 'Invite at most 20 people at a time.',
  already_member: 'One of these people is already a member.',
  already_invited: 'One of these people is already invited.',
  conversation_not_promotable:
    'This chat cannot become a Collaborative Session. A private chat, or one that read your repository or SharePoint files, stays with you.',
  collaborative_session_needs_invitation: 'People join a Collaborative Session by invitation.',
  conversation_already_promoted: 'This chat is already a Collaborative Session.',
  collaborative_session_agent_unavailable: 'No agent can run this session for you.',
  agent_not_allowed_in_channels:
    'Your agent is not allowed in shared sessions. Allow it in channels on its settings first.',
  invitation_not_pending: 'This invitation was already answered.',
  invitation_not_found: 'This invitation is no longer there.',
  member_lacks_chat: 'You cannot use chat here, so you cannot join.',
  member_limit_reached: 'The session is full.',
  channel_archived: 'The session is archived.',
  channel_role_required: 'Only owners and managers can do this.',
  harness_not_found: 'You do not lend anything to this session.',
}

export const collabErrorText = (error: unknown, fallback: string): string => {
  const code = channelErrorCode(error)
  return (code && ERRORS[code]) || fallback
}

export const CONSENT_LABEL =
  'I lend what I picked to this session. Every use runs as me and is checked against my guard rails first (if the check cannot run, the use is refused), and everyone in the main session can read what it finds and my guard rails.'

export const NO_DECISION_FUNCTION =
  'No AI model is set up on this instance, so your guard rails cannot be checked. Anything you lend is refused for other people until an admin sets one up.'

export const SCOPE_HELP =
  'Pick what the session may use. Connections lend only what can read. Nothing you leave unticked is lent.'

export const MAIN_SESSION_NOTE =
  'Only agents write in the main session. Work in your own session: when you agree with your agent, it carries your view here.'

export const otherSessionNote = (name: string): string =>
  `This is ${name}'s session. Only ${name} reads and writes in it.`
