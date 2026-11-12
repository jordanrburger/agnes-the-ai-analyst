import { useSyncExternalStore } from 'react'
import { pluralWord } from '../../patterns/pluralize'
import type { Published, WorkingCopy } from './api'

export interface PanelPreference {
  open: boolean
  tab: string
}

const STORAGE_KEY = 'agnes-editor-panels'
const preferences = new Map<string, PanelPreference>()
const aliases = new Map<string, string>()
const listeners = new Set<() => void>()
let loaded = false

function load(): void {
  if (loaded) return
  loaded = true
  try {
    const raw = sessionStorage.getItem(STORAGE_KEY)
    if (!raw) return
    const data = JSON.parse(raw) as {
      preferences?: Record<string, PanelPreference>
      aliases?: Record<string, string>
    }
    for (const [key, value] of Object.entries(data.preferences ?? {}))
      if (typeof value?.open === 'boolean' && typeof value.tab === 'string')
        preferences.set(key, { open: value.open, tab: value.tab })
    for (const [key, value] of Object.entries(data.aliases ?? {}))
      if (typeof value === 'string') aliases.set(key, value)
  } catch {
    return
  }
}

function save(): void {
  try {
    sessionStorage.setItem(
      STORAGE_KEY,
      JSON.stringify({
        preferences: Object.fromEntries(preferences),
        aliases: Object.fromEntries(aliases),
      }),
    )
  } catch {
    return
  }
}

function resolve(key: string): string {
  let current = key
  for (let hop = 0; hop < 4; hop += 1) {
    const next = aliases.get(current)
    if (next === undefined || next === current) break
    current = next
  }
  return current
}

function notify(): void {
  save()
  for (const listener of Array.from(listeners)) listener()
}

export function readPanel(key: string): PanelPreference | undefined {
  load()
  return preferences.get(resolve(key))
}

export function writePanel(key: string, preference: PanelPreference): void {
  load()
  preferences.set(resolve(key), preference)
  notify()
}

export function carryPanel(from: string, to: string): void {
  load()
  if (from === to) return
  const target = resolve(to)
  const source = resolve(from)
  if (source === target) return
  const saved = preferences.get(source)
  if (saved && !preferences.has(target)) preferences.set(target, saved)
  preferences.delete(source)
  aliases.set(source, target)
  notify()
}

export function resetPanels(): void {
  loaded = true
  preferences.clear()
  aliases.clear()
  notify()
}

export function usePanelPreference(key: string): PanelPreference | undefined {
  return useSyncExternalStore(
    (listener) => {
      listeners.add(listener)
      return () => {
        listeners.delete(listener)
      }
    },
    () => readPanel(key),
  )
}

export function documentKey(
  copy: Pick<WorkingCopy, 'id' | 'parent_working_copy_id'>,
  artifactId: string | null,
): string {
  return artifactId ?? copy.parent_working_copy_id ?? copy.id
}

export function effectivePanel(
  preference: PanelPreference | undefined,
  pagesPresent: boolean,
): PanelPreference {
  if (preference) return preference
  if (pagesPresent) return { open: true, tab: 'pages' }
  return { open: false, tab: 'comments' }
}

export type ReceiptAction =
  | { kind: 'apply'; artifactId: string; version: number }
  | { kind: 'reload' }

export function receiptForOpenCopy(
  copy: Pick<WorkingCopy, 'id' | 'parent_working_copy_id'>,
  result: Published,
): ReceiptAction {
  if (copy.parent_working_copy_id) return { kind: 'reload' }
  const home = result.home ?? { artifact_id: result.artifact_id, version: result.version }
  return { kind: 'apply', artifactId: home.artifact_id, version: home.version }
}

export function pagesNoun(count: number): string {
  return pluralWord(count, 'page')
}

export function isAlreadyPublished(target: {
  revision: number
  publishedRevision: number | null
  pendingPages?: number
}): boolean {
  return target.publishedRevision === target.revision && (target.pendingPages ?? 0) === 0
}

const REASONS: Record<string, string> = {
  invalid_content: 'Its text cannot be published as a page yet.',
  too_large: 'It is too large to publish.',
  quota_exceeded:
    'The daily publishing limit was reached. Try again after midnight UTC, or ask an admin to raise it.',
  retention_full: 'This page has reached its version limit. Ask an admin to raise it.',
  storage_failed: 'It could not be stored. Try again.',
  storage_unavailable: 'Storage is not available right now. Try again.',
  build_failed: 'It could not be built. Try again.',
  publish_in_progress: 'It is still being published. Try again in a moment.',
  pages_off: 'Pages are turned off for this instance.',
  conflict: 'Its page id is already used by something else.',
}

export function readableReason(
  error: { code?: string; message?: string } | null | undefined,
): string {
  if (!error) return 'It was not published.'
  const known = error.code ? REASONS[error.code] : undefined
  if (known) return known
  const message = (error.message ?? '').trim()
  if (message && /\s/.test(message) && !/^[a-z_]+$/.test(message)) return message
  return 'It was not published. Try again.'
}

export interface UnpublishedPage {
  id: string
  title: string
  reason: string
  kind: 'failed' | 'newer'
}

export function unpublishedPages(
  result: Published,
  titles: Readonly<Record<string, string>>,
): UnpublishedPage[] {
  const out: UnpublishedPage[] = []
  for (const page of result.pages ?? []) {
    const title = titles[page.working_copy_id] ?? 'Untitled page'
    if (page.outcome === 'failed' || page.outcome === 'blocked')
      out.push({
        id: page.working_copy_id,
        title,
        reason: readableReason(page.error),
        kind: 'failed',
      })
    else if (page.unpublished_changes)
      out.push({
        id: page.working_copy_id,
        title,
        reason: 'Published, newer edits are not published yet.',
        kind: 'newer',
      })
  }
  return out
}

export function failedCount(pages: readonly UnpublishedPage[]): number {
  return pages.filter((page) => page.kind === 'failed').length
}

export function partialHeadline(count: number): string {
  return `Document published; ${count} ${pagesNoun(count)} still unpublished`
}

export function discardBody(draftPages: number): string {
  return draftPages > 0
    ? `This deletes your unpublished text and its ${draftPages} draft ${pagesNoun(draftPages)}. Published versions are not affected.`
    : 'Your unpublished text is deleted. Published versions are not affected.'
}

type Identity = Pick<WorkingCopy, 'parent_working_copy_id' | 'artifact_id' | 'page_id'>

export function identityChanged(open: Identity, fresh: Identity): boolean {
  return (
    (open.parent_working_copy_id ?? null) !== (fresh.parent_working_copy_id ?? null) ||
    (open.artifact_id ?? null) !== (fresh.artifact_id ?? null) ||
    (open.page_id ?? null) !== (fresh.page_id ?? null)
  )
}

export async function leaveAfterSave(
  flush: () => Promise<string | undefined>,
  leave: () => void,
): Promise<'left' | 'unsaved'> {
  if ((await flush()) !== 'saved') return 'unsaved'
  leave()
  return 'left'
}

export function startHandoff(go: () => void, onStuck: () => void, waitMs: number): () => void {
  const timer = setTimeout(onStuck, waitMs)
  go()
  return () => clearTimeout(timer)
}
