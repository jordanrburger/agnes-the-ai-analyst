import type { PromptCommand } from '@keboola/design'
import type { components } from '../../api/schema'

export type MentionKind = 'agent' | 'table' | 'artifact' | 'person'

export interface MentionItem {
  kind: MentionKind
  id: string
  label: string
  detail?: string
}

const KIND_WORD: Readonly<Record<MentionKind, string>> = {
  agent: 'Agent',
  table: 'Table',
  artifact: 'Artifact',
  person: 'Person',
}

const PER_KIND = 40

const safeLabel = (label: string) =>
  label
    .replace(/[[\]]/g, (c) => (c === '[' ? '(' : ')'))
    .replace(/\s+/g, ' ')
    .trim()

export const mentionToken = (item: MentionItem) =>
  `@${safeLabel(item.label) || item.id} [${item.kind}:${item.id}]`

export const tableMentions = (
  tables: readonly components['schemas']['CatalogTableItem'][],
): MentionItem[] => {
  const visible = tables.filter((t) => t.id)
  const ordered = [
    ...visible.filter((t) => t.query_mode !== 'internal'),
    ...visible.filter((t) => t.query_mode === 'internal'),
  ]
  return ordered.map((t) => ({ kind: 'table', id: t.id, label: t.name || t.id }))
}

export const artifactMentions = (
  rows: readonly { id: string; title?: string | null }[],
): MentionItem[] =>
  rows.filter((a) => a.id).map((a) => ({ kind: 'artifact', id: a.id, label: a.title || a.id }))

export const personMentions = (
  users: readonly { email: string; name?: string | null }[],
): MentionItem[] =>
  users
    .filter((u) => u.email && !u.email.endsWith('@system.local'))
    .map((u) => ({ kind: 'person', id: u.email, label: u.name || u.email }))

export const agentMentions = (
  rows: readonly {
    id: string
    name?: string | null
    slug?: string | null
    role?: string | null
    is_default?: boolean | null
    mine?: boolean | null
  }[],
  self: string | null = null,
): MentionItem[] =>
  rows
    .filter((a) => a.id && (self ? a.id !== self : !(a.is_default && a.mine)))
    .map((a) => ({
      kind: 'agent',
      id: a.slug || a.id,
      label: a.name || a.slug || a.id,
      detail: a.role?.trim() || undefined,
    }))

const fold = (text: string) => text.normalize('NFD').replace(/\p{M}/gu, '').toLowerCase()

const matches = (item: MentionItem, needle: string) => {
  if (!needle || item.kind === 'artifact' || item.kind === 'person') return true
  if (item.kind === 'agent') {
    const haystack = fold(`${item.label} ${item.id}`)
    return needle.split(/\s+/).every((term) => haystack.includes(term))
  }
  return fold(item.label).includes(needle) || fold(item.id).includes(needle)
}

export const mentionCommands = (items: readonly MentionItem[], query = ''): PromptCommand[] => {
  const needle = fold(query.trim())
  const counts: Record<MentionKind, number> = { agent: 0, table: 0, artifact: 0, person: 0 }
  return items.flatMap((item) => {
    if (!matches(item, needle)) return []
    if (counts[item.kind] >= PER_KIND) return []
    counts[item.kind] += 1
    return [
      {
        label: item.label,
        value: mentionToken(item),
        description: item.kind === 'person' ? item.id : item.detail,
        group: item.kind,
      },
    ]
  })
}

export const mentionGroupHeading = (group: string) =>
  group in KIND_WORD ? `${KIND_WORD[group as MentionKind]}s` : group
