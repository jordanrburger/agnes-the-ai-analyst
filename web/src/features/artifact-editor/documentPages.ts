import { useSyncExternalStore } from 'react'
import type { Published, WorkingCopy } from './api'

export interface PanelPreference {
  open: boolean
  tab: string
}

const preferences = new Map<string, PanelPreference>()
const aliases = new Map<string, string>()
const listeners = new Set<() => void>()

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
  for (const listener of Array.from(listeners)) listener()
}

export function readPanel(key: string): PanelPreference | undefined {
  return preferences.get(resolve(key))
}

export function writePanel(key: string, preference: PanelPreference): void {
  preferences.set(resolve(key), preference)
  notify()
}

export function carryPanel(from: string, to: string): void {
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
  return count === 1 ? 'page' : 'pages'
}

export function isAlreadyPublished(target: {
  revision: number
  publishedRevision: number | null
  pendingPages?: number
}): boolean {
  return target.publishedRevision === target.revision && (target.pendingPages ?? 0) === 0
}

export interface UnpublishedPage {
  id: string
  title: string
  reason: string
}

export function unpublishedPages(
  result: Published,
  titles: Readonly<Record<string, string>>,
): UnpublishedPage[] {
  return (result.pages ?? [])
    .filter((page) => page.outcome === 'failed' || page.outcome === 'blocked')
    .map((page) => ({
      id: page.working_copy_id,
      title: titles[page.working_copy_id] ?? 'Untitled page',
      reason: page.error?.message ?? 'It was not published.',
    }))
}

export function partialHeadline(count: number): string {
  return `Document published; ${count} ${pagesNoun(count)} still unpublished`
}
