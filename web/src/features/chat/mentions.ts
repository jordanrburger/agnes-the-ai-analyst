import type { PromptCommand } from '@keboola/design'
import type { components } from '../../api/schema'

export type MentionKind = 'table' | 'artifact' | 'person'

export interface MentionItem {
  kind: MentionKind
  id: string
  label: string
}

const KIND_WORD: Readonly<Record<MentionKind, string>> = {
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

export const insertMention = (text: string, caret: number, item: MentionItem) => {
  const token = `${mentionToken(item)} `
  return { value: text.slice(0, caret) + token + text.slice(caret), caret: caret + token.length }
}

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

const fold = (text: string) =>
  text
    .normalize('NFD')
    .replace(/\p{M}/gu, '')
    .toLowerCase()

const matches = (item: MentionItem, needle: string) =>
  !needle ||
  item.kind !== 'table' ||
  fold(item.label).includes(needle) ||
  fold(item.id).includes(needle)

export const mentionCommands = (items: readonly MentionItem[], query = ''): PromptCommand[] => {
  const needle = fold(query.trim())
  const counts: Record<MentionKind, number> = { table: 0, artifact: 0, person: 0 }
  return items.flatMap((item) => {
    if (!matches(item, needle)) return []
    if (counts[item.kind] >= PER_KIND) return []
    counts[item.kind] += 1
    return [
      {
        label: item.label,
        value: mentionToken(item),
        description: item.kind === 'person' ? item.id : undefined,
        group: item.kind,
      },
    ]
  })
}

export const mentionGroupHeading = (group: string) =>
  group === 'table' || group === 'artifact' || group === 'person' ? `${KIND_WORD[group]}s` : group

export const mentionFromCommand = (
  command: PromptCommand,
  items: readonly MentionItem[],
): MentionItem | undefined => items.find((item) => mentionToken(item) === command.value)
