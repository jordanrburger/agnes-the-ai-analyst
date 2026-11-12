import type { components } from '../../api/schema'

export type SkillsCatalog = components['schemas']['ChatSkillsCatalog']

export interface SlashItem {
  name: string
  description: string
  source: string
  kind: 'skill' | 'command'
}

export const slashItems = (catalog: SkillsCatalog): SlashItem[] => [
  ...catalog.skills.map((s) => ({
    name: s.name,
    description: s.description ?? '',
    source: s.source,
    kind: 'skill' as const,
  })),
  ...catalog.commands.map((c) => ({
    name: c.name,
    description: c.description ?? '',
    source: c.source,
    kind: 'command' as const,
  })),
]

const needleOf = (value: string) => /^\/(\S*)/.exec(value)?.[1] ?? ''

export const slashEmptyText = (available: number, value: string) => {
  const needle = needleOf(value)
  return available > 0 && needle
    ? `No skill or command matches "/${needle}"`
    : 'No skills or commands available.'
}
