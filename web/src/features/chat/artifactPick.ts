import { matchesAllTerms } from '../../patterns/quickFilter'
import type { components } from '../../api/schema'

export const MAX_ARTIFACTS = 5

export type ArtifactRow = components['schemas']['ArtifactListItem']

export interface StagedArtifact {
  ref: string
  id: string | null
  title: string
  version: number | null
  url?: string
}

export type StageOutcome = 'added' | 'duplicate' | 'full' | 'invalid'

const ID_LENGTH = 20
const REF = /^[A-Za-z0-9_-]{1,64}$/

export const parseArtifactRef = (input: string): string | null => {
  const value = input.trim()
  if (!value) return null
  if (REF.test(value)) return value
  let url: URL
  try {
    url = new URL(value, 'https://placeholder.invalid/')
  } catch {
    return null
  }
  const fromQuery = url.searchParams.get('artifact')
  if (fromQuery && REF.test(fromQuery)) return fromQuery
  const parts = url.pathname.split('/').filter(Boolean)
  for (let i = 0; i + 1 < parts.length; i += 1) {
    const next = parts[i + 1]
    if ((parts[i] === 'p' || parts[i] === 'artifacts') && next && REF.test(next)) return next
  }
  return null
}

export const isLinkInput = (query: string) => {
  const q = query.trim()
  return /^https?:\/\//i.test(q) || q.startsWith('/')
}

export const pastedRef = (query: string): string | null => {
  const q = query.trim()
  const ref = parseArtifactRef(q)
  if (!ref) return null
  return isLinkInput(q) || q.length >= ID_LENGTH ? ref : null
}

export const filterRows = (rows: readonly ArtifactRow[], query: string) => {
  if (!query.trim()) return [...rows]
  return rows.filter((row) =>
    matchesAllTerms(
      [row.title, row.owner_name, row.owner_email].map((v) => (typeof v === 'string' ? v : '')),
      query,
    ),
  )
}

export const rowsToShow = (rows: readonly ArtifactRow[], loadedQuery: string, query: string) => {
  const loaded = loadedQuery.trim().toLowerCase()
  const typed = query.trim().toLowerCase()
  return loaded && loaded === typed ? [...rows] : filterRows(rows, query)
}

export const itemFromRow = (row: ArtifactRow): StagedArtifact => ({
  ref: row.id,
  id: row.id,
  title: typeof row.title === 'string' ? row.title : '',
  version: typeof row.head_version === 'number' ? row.head_version : null,
  ...(row.url?.startsWith('https://') ? { url: row.url } : {}),
})

export const itemFromRef = (ref: string, rows: readonly ArtifactRow[]): StagedArtifact => {
  const known = rows.find((row) => row.id === ref || row.share_id === ref)
  return known ? { ...itemFromRow(known), ref } : { ref, id: null, title: '', version: null }
}

export const artifactLabel = (item: {
  ref: string
  title?: string | null
  version?: number | null
}) => {
  const base = item.title?.trim() || `Artifact ${item.ref}`
  const title = base.length > 60 ? `${base.slice(0, 59)}…` : base
  return typeof item.version === 'number' ? `${title} · v${item.version}` : title
}

const sameArtifact = (a: StagedArtifact, b: StagedArtifact) =>
  a.ref === b.ref || (a.id !== null && a.id === b.id)

export const stageArtifact = (
  staged: readonly StagedArtifact[],
  item: StagedArtifact,
): { outcome: StageOutcome; staged: StagedArtifact[] } => {
  if (!REF.test(item.ref)) return { outcome: 'invalid', staged: [...staged] }
  if (staged.some((s) => sameArtifact(s, item)))
    return { outcome: 'duplicate', staged: [...staged] }
  if (staged.length >= MAX_ARTIFACTS) return { outcome: 'full', staged: [...staged] }
  return { outcome: 'added', staged: [...staged, item] }
}

export const isStaged = (staged: readonly StagedArtifact[], row: ArtifactRow) =>
  staged.some((s) => s.id === row.id || s.ref === row.id)

export const restoreArtifacts = (
  staged: readonly StagedArtifact[],
  items: readonly StagedArtifact[],
) => {
  const merged: StagedArtifact[] = []
  for (const item of [...items, ...staged]) {
    if (REF.test(item.ref) && !merged.some((m) => sameArtifact(m, item))) merged.push(item)
  }
  return merged
}

const WORDS = ['one', 'two', 'three', 'four', 'five', 'six', 'seven', 'eight', 'nine']

export const overCapLabel = (count: number, queued = 0) => {
  const total = count + queued
  if (total <= MAX_ARTIFACTS) return ''
  const extra = total - MAX_ARTIFACTS
  const held = queued > 0 ? ' with the queued message' : ''
  return `${total} of ${MAX_ARTIFACTS}${held} — remove ${WORDS[extra - 1] ?? String(extra)} to send`
}

export const artifactWire = (items: readonly StagedArtifact[]) => items.map(({ ref }) => ({ ref }))
