import { z } from 'zod'
import type { BuilderMessage } from '../../patterns'
import { EMPTY_DRAFT, type PackageDraft } from './draft'
import { pluralWord } from '../../patterns/pluralize'

const DRAFT_KEY = 'agnes_pkg_builder_draft_v1'

export const CONNECT_HREF = '/admin/data-sources?add=1&from=package-builder'

export const REGISTER_HREF = '/admin/tables'

const Stored = z.object({
  reason: z.literal('connect'),
  draft: z
    .object({
      name: z.string(),
      slug: z.string(),
      slugTouched: z.boolean(),
      description: z.string(),
      status: z.string(),
      category: z.string(),
      questions: z.string(),
      tables: z.array(z.string()),
      groups: z.record(z.string(), z.enum(['available', 'required'])),
    })
    .partial(),
  knownTables: z.array(z.string()).catch([]),
  messages: z.array(z.object({ role: z.enum(['user', 'assistant']), text: z.string() })).catch([]),
})

export interface ParkedPackage {
  draft: PackageDraft
  knownTables: string[]
  messages: BuilderMessage[]
}

export interface Resumed {
  draft: PackageDraft
  added: number
}

export function parkPackageDraft(
  parked: ParkedPackage,
  storage: Storage | null = localStorageOrNull(),
): void {
  try {
    storage?.setItem(DRAFT_KEY, JSON.stringify({ reason: 'connect', ...parked }))
  } catch {
    return
  }
}

export function readParkedPackage(
  storage: Storage | null = localStorageOrNull(),
): ParkedPackage | null {
  try {
    const raw = storage?.getItem(DRAFT_KEY)
    if (!raw) return null
    const parsed = Stored.safeParse(JSON.parse(raw))
    if (!parsed.success) return null
    const { draft, knownTables, messages } = parsed.data
    return { draft: { ...EMPTY_DRAFT, ...draft }, knownTables, messages }
  } catch {
    return null
  }
}

export function discardParkedPackage(storage: Storage | null = localStorageOrNull()): void {
  try {
    storage?.removeItem(DRAFT_KEY)
  } catch {
    return
  }
}

export function resumeParkedPackage(parked: ParkedPackage, registry: string[]): Resumed {
  const known = new Set(parked.knownTables)
  const fresh = registry.filter((id) => !known.has(id) && !parked.draft.tables.includes(id))
  return {
    draft: { ...parked.draft, tables: [...parked.draft.tables, ...fresh] },
    added: fresh.length,
  }
}

export function returnNote(added: number): string {
  return added > 0
    ? `Back in your package, and the ${added === 1 ? 'table' : `${added} tables`} you just registered ${pluralWord(added, 'is', 'are')} added below.`
    : 'Back in your package — nothing you typed was lost. Nothing new was registered, so there is nothing to add yet.'
}

function localStorageOrNull(): Storage | null {
  try {
    return window.localStorage
  } catch {
    return null
  }
}
