import type { components } from '../../api/schema'
import { pluralize } from '../../patterns/pluralize'

export type BrainResult = components['schemas']['BrainOut']

export type BrainState = BrainResult['state']

export type BrainOutcome = BrainResult['result']

export interface BrainFields {
  brain_state?: BrainState
  brain_domain_label?: string | null
  brain_available?: boolean | null
  can_add_to_brain?: boolean | null
  can_remove_from_brain?: boolean | null
  head_summary?: string | null
}

export interface MarkFinalTarget {
  id: string
  title: string
  summary: string | null
  canAddToBrain: boolean
  reach: string
  brainAvailable?: boolean
}

export const DESCRIPTION_MAX = 2000

export function firstSentence(text: string): string {
  const match = /^.*?[.!?](?=\s|$)/s.exec(text.trim())
  return match ? match[0] : text.trim()
}

export function summarizeBulk(results: readonly (BrainResult | null)[]): string {
  const done = results.length
  const added = results.filter((r) => r?.state === 'added').length
  const ownerOnly = results.filter((r) => r?.result === 'owner_only').length
  const notAdded = done - added - ownerOnly
  return [
    added > 0 ? `${pluralize(added, 'artifact')} sourced for the Brain` : '',
    notAdded > 0 ? `${pluralize(notAdded, 'artifact')} not sourced` : '',
    ownerOnly > 0 ? `${pluralize(ownerOnly, 'artifact')} only the owner can source` : '',
  ]
    .filter(Boolean)
    .join(', ')
}

export function brainMessage(message: string | null | undefined, fallback: string): string {
  return message ? firstSentence(message) : fallback
}

const ACCESS_REACH: Record<string, string> = {
  only_owner: 'only you',
  selected: 'the people and groups it is shared with',
  everyone: 'everyone signed in',
  public: 'anyone with the link',
}

export function reachWords(accessLabel?: string | null, reachText?: string | null): string {
  const fromLabel = accessLabel ? ACCESS_REACH[accessLabel] : undefined
  if (fromLabel) return fromLabel
  const text = reachText?.trim()
  if (text) return text.charAt(0).toLowerCase() + text.slice(1)
  return 'the people it is shared with'
}

export function detailTarget(
  id: string,
  a: BrainFields & {
    title?: string | null
    access_label?: string | null
    visibility?: string | null
    instance_audience?: string | null
    everyone_ended?: boolean | null
    reach?: { who?: { text?: string } | null } | null
    settings?: { reach?: { who?: { text?: string } | null } | null } | null
  },
  reach?: string,
): MarkFinalTarget {
  const everyone =
    a.visibility === 'instance' && a.instance_audience === 'everyone' && a.everyone_ended !== true
  return {
    id,
    title: a.title || 'Untitled artifact',
    summary: a.head_summary ?? null,
    canAddToBrain: a.can_add_to_brain === true,
    brainAvailable: a.brain_available === true,
    reach: reachWords(
      a.access_label ?? (everyone ? 'everyone' : null),
      reach ?? a.reach?.who?.text ?? a.settings?.reach?.who?.text,
    ),
  }
}

export function rowTarget(
  row: BrainFields & {
    id: string
    title?: string | null
    access_label?: string | null
    owner_user_id?: string | null
  },
  me: { userId: string | null; isAdmin: boolean; available: boolean },
): MarkFinalTarget {
  return {
    id: row.id,
    title: row.title || 'Untitled artifact',
    summary: row.head_summary ?? null,
    canAddToBrain:
      row.can_add_to_brain ?? (me.isAdmin || (!!me.userId && row.owner_user_id === me.userId)),
    brainAvailable: row.brain_available ?? me.available,
    reach: reachWords(row.access_label),
  }
}
