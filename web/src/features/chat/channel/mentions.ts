import type { ChannelMember } from '../../channels/api'

export type MentionKind = 'person' | 'agent'

export type MentionChunk =
  | { type: 'text'; text: string }
  | { type: 'mention'; handle: string; target: MentionKind }

const MENTION_IN_TEXT =
  /(?<![\p{L}\p{N}_@.])@((?:[\p{L}\p{N}_.+-]|(?<=[\p{L}\p{N}_])'(?=[\p{L}\p{N}_]))+(?:@[\p{L}\p{N}_-]+(?:\.[\p{L}\p{N}_-]+)+)?)(?![\p{L}\p{N}_@＠+-]|\.[\p{L}\p{N}_]|'[\p{L}\p{N}_])/gu

const RESOLVABLE_HANDLE =
  /^(?:[\p{L}\p{N}_.+-]|(?<=[\p{L}\p{N}_])'(?=[\p{L}\p{N}_]))+(?:@[\p{L}\p{N}_-]+(?:\.[\p{L}\p{N}_-]+)+)?$/u

export const foldText = (text: string | null | undefined): string =>
  (text ?? '')
    .normalize('NFD')
    .replace(/[̀-ͯ]/g, '')
    .toLowerCase()

export const matchesTerms = (haystack: string, query: string): boolean => {
  const terms = foldText(query).split(/\s+/).filter(Boolean)
  const folded = foldText(haystack)
  return terms.every((term) => folded.includes(term))
}

export const localPart = (email: string | null | undefined): string =>
  (email ?? '').split('@', 1)[0]?.toLowerCase() ?? ''

const localCounts = (members: readonly ChannelMember[]): Map<string, number> => {
  const counts = new Map<string, number>()
  for (const m of members) counts.set(localPart(m.email), (counts.get(localPart(m.email)) ?? 0) + 1)
  return counts
}

export const mentionTargets = (
  members: readonly ChannelMember[],
  agentSlug: string | null | undefined,
): Map<string, MentionKind> => {
  const targets = new Map<string, MentionKind>()
  const counts = localCounts(members)
  for (const m of members) {
    if (!m.email) continue
    targets.set(m.email.toLowerCase(), 'person')
    const local = localPart(m.email)
    if (counts.get(local) === 1) targets.set(local, 'person')
  }
  if (agentSlug) targets.set(agentSlug.toLowerCase(), 'agent')
  return targets
}

export const splitMentions = (
  text: string,
  targets: ReadonlyMap<string, MentionKind>,
): MentionChunk[] => {
  const chunks: MentionChunk[] = []
  let last = 0
  for (const found of text.matchAll(MENTION_IN_TEXT)) {
    const handle = (found[1] ?? '').replace(/\.+$/u, '')
    const target = handle ? targets.get(handle.toLowerCase()) : undefined
    if (!target) continue
    const start = found.index
    if (start > last) chunks.push({ type: 'text', text: text.slice(last, start) })
    chunks.push({ type: 'mention', handle, target })
    last = start + 1 + handle.length
  }
  if (last < text.length) chunks.push({ type: 'text', text: text.slice(last) })
  return chunks
}

export interface MentionOption {
  kind: 'agent' | 'member'
  handle: string
  label: string
  detail: string
  disabled: boolean
  reason: string
}

export const memberOptions = (
  members: readonly ChannelMember[],
  viewerId: string | null,
  agentSlug: string | null | undefined,
): MentionOption[] => {
  const reserved = (agentSlug ?? '').toLowerCase()
  const counts = localCounts(members)
  return members
    .filter((m) => m.email && m.user_id !== viewerId)
    .map((m): MentionOption => {
      const email = m.email ?? ''
      const local = localPart(email)
      const handle =
        (counts.get(local) ?? 0) > 1 || local === reserved ? email.toLowerCase() : local
      return {
        kind: 'member',
        handle,
        label: m.name || local,
        detail: email,
        disabled: false,
        reason: '',
      }
    })
    .filter((option) => RESOLVABLE_HANDLE.test(option.handle))
}

const commonPrefix = (a: string, b: string): number => {
  let i = 0
  while (i < a.length && i < b.length && a[i] === b[i]) i += 1
  return i
}

export const insertMention = (
  before: string,
  after: string,
  handle: string,
): { value: string; caret: number } => {
  const start = commonPrefix(before, after)
  const insert = `@${handle} `
  return {
    value: after.slice(0, start) + insert + after.slice(start),
    caret: start + insert.length,
  }
}
