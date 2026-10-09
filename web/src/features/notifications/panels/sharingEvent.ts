import { bodyParts } from './panelFor'

export interface SharingEvent {
  type: 'declined' | 'approved' | 'added' | 'removed' | 'other'
  group: string | null
  headline: string
}

/** Reads the owner's sharing notice (`Share with X declined · Admin`,
    `Shared with X`, `Removed from X · Admin`) into what happened and to which group. */
export function sharingEvent(
  kind: string,
  title: string,
  body: string | null | undefined,
): SharingEvent {
  const { event, details } = bodyParts(body)
  const actor = details[0] || 'An admin'
  const declined = /^Share with (.+) declined$/.exec(event)?.[1]
  if (declined) {
    return {
      type: 'declined',
      group: declined,
      headline: `${actor} declined sharing with ${declined}`,
    }
  }
  const removed = /^Removed from (.+)$/.exec(event)?.[1]
  if (removed) return { type: 'removed', group: removed, headline: `${actor} removed ${removed}` }
  const shared = /^Shared with (.+)$/.exec(event)?.[1]
  if (shared) {
    return kind === 'agent_share_changed'
      ? { type: 'added', group: shared, headline: `${actor} added ${shared}` }
      : { type: 'approved', group: shared, headline: `Approved · ${shared} can use it` }
  }
  return { type: 'other', group: null, headline: event || title }
}
