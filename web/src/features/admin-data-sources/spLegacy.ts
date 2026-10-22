import type { components } from '../../api/schema'

export type SplitApplyBody = components['schemas']['SplitApplyBody']
export type ConsolidateBody = components['schemas']['ConsolidateCollectionsBody']
export type SplitMergeBody = components['schemas']['SplitMergeBody']

const rec = (v: unknown): Record<string, unknown> =>
  v && typeof v === 'object' ? (v as Record<string, unknown>) : {}
const list = (v: unknown): unknown[] => (Array.isArray(v) ? v : [])
const num = (v: unknown) => (typeof v === 'number' && Number.isFinite(v) ? v : 0)
export const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`

export interface CollectionChoice {
  collectionId: string
  collectionName: string
  perFolder: boolean
}

export function collectionProblem(c: CollectionChoice): string | null {
  const id = c.collectionId.trim()
  const name = c.collectionName.trim()
  if (id && name) return 'Collection id and collection name are mutually exclusive — pick one.'
  if (c.perFolder && (id || name))
    return 'One collection per folder and an explicit collection are mutually exclusive — pick one.'
  return null
}

export interface SplitForm extends CollectionChoice {
  n: string
  minModified: string
  transport: string
  retryMode: string
}

export const EMPTY_SPLIT: SplitForm = {
  n: '4',
  minModified: '',
  transport: '',
  retryMode: '',
  collectionId: '',
  collectionName: '',
  perFolder: false,
}

export function splitParts(raw: string): number | null {
  const n = Number(raw)
  return Number.isInteger(n) && n >= 1 && n <= 50 ? n : null
}

export function splitProblem(form: SplitForm): string | null {
  if (splitParts(form.n) === null) return 'Number of parts must be a whole number between 1 and 50.'
  return collectionProblem(form)
}

export function splitPlanQuery(form: SplitForm) {
  return {
    n: splitParts(form.n) ?? 4,
    ...(form.minModified ? { min_modified: form.minModified } : {}),
    ...(form.collectionId.trim() ? { target_collection_id: form.collectionId.trim() } : {}),
    ...(form.collectionName.trim() ? { target_name: form.collectionName.trim() } : {}),
    ...(form.perFolder ? { per_folder_collections: true } : {}),
  }
}

export function splitApplyBody(form: SplitForm, start: boolean): SplitApplyBody {
  return {
    n: splitParts(form.n) ?? 4,
    start,
    per_folder_collections: form.perFolder,
    ...(form.minModified ? { min_modified: form.minModified } : {}),
    ...(form.transport ? { transport: form.transport as 'sync' | 'batch' } : {}),
    ...(form.retryMode ? { retry_mode: form.retryMode } : {}),
    ...(form.collectionId.trim() ? { target_collection_id: form.collectionId.trim() } : {}),
    ...(form.collectionName.trim() ? { target: { name: form.collectionName.trim() } } : {}),
  }
}

function collectionLine(collection: unknown, when: string): string | null {
  if (collection === undefined) return null
  if (collection === null) return 'Every folder will mint its own collection.'
  const c = rec(collection)
  const name = String(c.name ?? '')
  const label = c.id ? `${name} (existing, id ${String(c.id)})` : `${name} (new — created ${when})`
  return `Every part's scopes will route to one shared collection: ${label}.`
}

export interface SplitPlanView {
  parts: { key: string; name: string; folders: number; documents: number }[]
  total: number
  collection: string | null
  looseFiles: string[]
}

export function splitPlan(raw: unknown): SplitPlanView {
  const body = rec(raw)
  return {
    parts: list(body.groups).map((g, i) => {
      const group = rec(g)
      return {
        key: String(i),
        name: String(group.name ?? `Part ${i + 1}`),
        folders: list(group.folders).length,
        documents: num(group.documents),
      }
    }),
    total: num(body.total_documents),
    collection: collectionLine(
      'collection' in body ? body.collection : undefined,
      'when you create the connections',
    ),
    looseFiles: list(body.loose_root_files).map(String),
  }
}

export function looseFilesText(files: readonly string[], covered: boolean): string | null {
  if (files.length === 0) return null
  const shown = files.slice(0, 10).join(', ') + (files.length > 10 ? ', …' : '')
  return covered
    ? `${plural(files.length, 'document')} sit directly at a drive root — covered by the remainder shard at crawl time: ${shown}`
    : `${plural(files.length, 'document')} sit directly at the drive root and will not be covered by any part: ${shown}`
}

export interface ConsolidateForm {
  name: string
  targetId: string
  siblings: boolean
}

export function consolidateBody(form: ConsolidateForm, dryRun: boolean): ConsolidateBody | string {
  const name = form.name.trim()
  const id = form.targetId.trim()
  if (name && id) return 'Target collection id and target name are mutually exclusive — pick one.'
  if (!name && !id) return 'Enter a target collection id, or a name for a new one.'
  return {
    dry_run: dryRun,
    include_split_siblings: form.siblings,
    ...(id ? { target_collection_id: id } : { target: { name } }),
  }
}

export interface ConsolidatePreview {
  summary: string
  problems: string[]
  sources: number
}

export function consolidatePreview(raw: unknown): ConsolidatePreview {
  const body = rec(raw)
  const sources = list(body.sources)
  const files = sources.reduce<number>((sum, s) => sum + num(rec(s).file_count), 0)
  const target = rec(body.target)
  const targetLabel = target.id
    ? `${String(target.name ?? '')} (existing, id ${String(target.id)})`
    : `${String(target.name ?? '')} (new — created on Execute)`
  const connections = list(body.connection_ids)
  const blocking = list(body.blocking)
  const running = list(body.running).map(String)
  const mirrored = list(body.mirrored_sources)
  const problems: string[] = []
  if (mirrored.length)
    problems.push(
      `${plural(mirrored.length, 'collection')} contain a mirrored scope — Execute would be refused.`,
    )
  if (blocking.length)
    problems.push(
      `${plural(blocking.length, 'collection')} still shared with another, unrelated connection — Execute would be refused.`,
    )
  if (running.length)
    problems.push(
      `${plural(running.length, 'connection')} in this family have a crawl queued or running (${running.join(', ')}) — Execute would be refused.`,
    )
  return {
    summary: `Would fold ${plural(sources.length, 'collection')} (${plural(files, 'document')} total)${connections.length > 1 ? ` across ${connections.length} connections` : ''} into ${targetLabel}.`,
    problems,
    sources: sources.length,
  }
}

export interface MergePreview {
  text: string
  siblings: number
  ok: boolean
}

export function mergePreview(raw: unknown, name: string): MergePreview {
  const body = rec(raw)
  const siblings = list(body.siblings)
  const blocking = list(body.blocking)
  if (siblings.length === 0)
    return {
      text: "No sibling connections found (named like this one's own split family) — nothing to merge.",
      siblings: 0,
      ok: false,
    }
  if (blocking.length)
    return {
      text: `${plural(blocking.length, 'scope collection')} still shared with a connection outside this merge — merging would be refused.`,
      siblings: siblings.length,
      ok: false,
    }
  const scopes = siblings.reduce<number>((sum, s) => sum + num(rec(s).scopes_moved), 0)
  return {
    text: `This will fold ${plural(siblings.length, 'sibling connection')} (${plural(scopes, 'scope')} total) into "${name}", carrying over their crawl and claim extraction progress. This cannot be undone.`,
    siblings: siblings.length,
    ok: true,
  }
}
