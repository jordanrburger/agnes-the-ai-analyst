import type { WebhookTrigger } from './types'

type StartFields = Pick<
  WebhookTrigger,
  'armed' | 'provider' | 'declared_event' | 'pending_event' | 'latest_start' | 'active_start'
>

export type PendingKind = 'activate' | 'activate_then_rearm' | 'dropped' | 'dropped_then_off'

export interface StartState {
  armJira: boolean
  jira: boolean
  shownEvent: { site: string; project: string } | null
  pending: { kind: PendingKind; event: { site: string; project: string } | null } | null
  rearmNote: boolean
}

export function startState(data: StartFields | undefined): StartState {
  const armed = data?.armed === true
  const armJira = data?.latest_start === 'jira'
  const jira = armed ? data?.provider === 'jira' : armJira
  const event = data?.pending_event ?? null
  const shownEvent = data?.declared_event ?? event
  const active = data?.active_start ?? null
  const latest = data?.latest_start ?? null
  const kindChanges = active !== null && latest !== active
  let kind: PendingKind | null = null
  if (kindChanges && latest === null) kind = armed ? 'dropped_then_off' : 'dropped'
  else if (kindChanges) kind = armed ? 'activate_then_rearm' : 'activate'
  else if (event) kind = 'activate'
  const rearmNote =
    armed && !kindChanges && active !== null && (active === 'jira') !== (data?.provider === 'jira')
  return { armJira, jira, shownEvent, pending: kind ? { kind, event } : null, rearmNote }
}

export function pendingText(pending: NonNullable<StartState['pending']>): string {
  const where = pending.event
    ? `starts on ${pending.event.project} on ${pending.event.site}`
    : 'starts differently'
  switch (pending.kind) {
    case 'dropped':
      return 'The saved version no longer has this start. Activate it to switch.'
    case 'dropped_then_off':
      return 'The saved version no longer has this start. Activate it, then turn the start off.'
    case 'activate_then_rearm':
      return `The saved version ${where}. Activate it, then turn the start off and on again.`
    default:
      return `The saved version ${where}. Activate it to switch.`
  }
}
