export type BrainState = 'added' | 'declined' | null

export type BrainOutcome = 'added' | 'declined' | 'removed' | 'owner_only' | 'unchanged'

export interface BrainResult {
  state: BrainState
  result: BrainOutcome
  domain_id: string | null
  domain_label: string | null
  listed_on_brain_page: boolean
  description: string | null
  message: string
}

export interface BrainFields {
  brain_state?: BrainState
  brain_domain_label?: string | null
  brain_available?: boolean
  can_add_to_brain?: boolean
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
  return `${added} added to the Brain, ${notAdded} not added${
    ownerOnly > 0 ? `, ${ownerOnly} only the owner can add` : ''
  }`
}

export function detailTarget(
  id: string,
  a: BrainFields & { title?: string | null; reach?: { who?: { text?: string } | null } | null },
  reach?: string,
): MarkFinalTarget {
  return {
    id,
    title: a.title || 'Untitled artifact',
    summary: a.head_summary ?? null,
    canAddToBrain: a.can_add_to_brain === true,
    brainAvailable: a.brain_available === true,
    reach: reach ?? a.reach?.who?.text ?? 'the people it is shared with',
  }
}

const ACCESS_REACH: Record<string, string> = {
  only_owner: 'only you',
  selected: 'the people and groups it is shared with',
  everyone: 'everyone signed in',
  public: 'anyone with the link',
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
    reach: ACCESS_REACH[row.access_label ?? ''] ?? 'the people it is shared with',
  }
}
