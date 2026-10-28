import type { WebhookTrigger } from './types'

type StartFields = Pick<
  WebhookTrigger,
  'armed' | 'provider' | 'declared_event' | 'pending_event' | 'latest_start' | 'active_start'
>

export interface StartState {
  armJira: boolean
  jira: boolean
  shownEvent: { site: string; project: string } | null
  pendingNote: string | null
  rearmNote: boolean
}

export function startState(data: StartFields | undefined): StartState {
  const armed = data?.armed === true
  const armJira = data?.latest_start === 'jira'
  const jira = armed ? data?.provider === 'jira' : armJira
  const pending = data?.pending_event ?? null
  const shownEvent = data?.declared_event ?? pending
  const active = data?.active_start ?? null
  const kindChanges = active !== null && (data?.latest_start ?? null) !== active
  const where = pending ? `starts on ${pending.project} on ${pending.site}` : 'starts differently'
  let pendingNote: string | null = null
  if (kindChanges && (data?.latest_start ?? null) === null) {
    pendingNote = armed
      ? 'The saved version no longer has this start. Activate it, then turn the start off.'
      : 'The saved version no longer has this start. Activate it to switch.'
  } else if (kindChanges) {
    pendingNote = armed
      ? `The saved version ${where}. Activate it, then turn the start off and on again.`
      : `The saved version ${where}. Activate it to switch.`
  } else if (pending) {
    pendingNote = `The saved version ${where}. Activate it to switch.`
  }
  const rearmNote =
    armed && !kindChanges && active !== null && (active === 'jira') !== (data?.provider === 'jira')
  return { armJira, jira, shownEvent, pendingNote, rearmNote }
}
