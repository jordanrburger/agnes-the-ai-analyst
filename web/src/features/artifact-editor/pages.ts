import type { components } from '../../api/schema'
import {
  errorBody,
  errorCode,
  isNetworkError,
  readableError,
  type EditorApi,
  type PageItem,
} from './api'

export const PAGES_OFF = 'artifact_knowledge_spaces_disabled'

const REFUSAL_CODES: ReadonlySet<string> = new Set([
  PAGES_OFF,
  'invalid_state',
  'not_found',
  'finalized',
  'insufficient_level',
])

export function isPageRefusal(error: unknown): boolean {
  return REFUSAL_CODES.has(errorCode(error))
}

export function refusalReason(error: unknown): string {
  if (errorCode(error) === PAGES_OFF) return 'Pages are switched off on this instance.'
  return readableError(error, 'This page can no longer be changed.')
}

const KEPT = 'Your draft is kept; you can read it, download it or delete it.'

export function pageLock(input: {
  pageId: string | null
  pages: readonly PageItem[] | undefined
  error: unknown
  withTrashed?: boolean
}): string | null {
  if (input.pageId === null) return null
  if (input.error) {
    return errorCode(input.error) === PAGES_OFF
      ? `Pages are switched off on this instance. ${KEPT}`
      : null
  }
  if (!input.pages) return null
  const page = input.pages.find((row) => row.id === input.pageId)
  if (!page) return input.withTrashed === false ? null : `This page no longer exists. ${KEPT}`
  if (page.trashed_at) {
    return `This page is in the trash. Restore it on the artifact page to carry on. ${KEPT}`
  }
  return null
}

export function liveSubpages(pages: readonly PageItem[] | undefined): PageItem[] {
  return (pages ?? []).filter((page) => page.id !== 'home' && !page.trashed_at)
}

export function draftKey(pageId: string | null): string {
  return pageId ?? 'home'
}

export async function draftPages(api: EditorApi, artifactId: string): Promise<ReadonlySet<string>> {
  const found = new Set<string>()
  let cursor: string | undefined
  for (;;) {
    const list = await api.mine(cursor)
    for (const copy of list.data) {
      if (copy.artifact_id === artifactId && !copy.access_lost && copy.kind !== 'html')
        found.add(draftKey(copy.page_id ?? null))
    }
    if (!list.has_more || !list.next_cursor || list.next_cursor === cursor) break
    cursor = list.next_cursor
  }
  return found
}

export async function changedPages(
  api: Pick<EditorApi, 'mine'>,
  artifactId: string,
): Promise<ReadonlySet<string>> {
  const found = new Set<string>()
  let cursor: string | undefined
  for (;;) {
    const list = await api.mine(cursor)
    for (const copy of list.data) {
      if (copy.artifact_id !== artifactId || copy.access_lost || copy.kind === 'html') continue
      if (copy.revision > 1 && copy.published_revision !== copy.revision)
        found.add(draftKey(copy.page_id ?? null))
    }
    if (!list.has_more || !list.next_cursor || list.next_cursor === cursor) break
    cursor = list.next_cursor
  }
  return found
}

export type SwitchResult =
  | { ok: true; workingCopyId: string }
  | { ok: false; message: string; handoff: { artifactId: string; pageId: string | null } | null }

export async function switchDraft(input: {
  artifactId: string
  pageId: string | null
  settle: () => Promise<boolean>
  open: (artifactId: string, pageId: string | null) => Promise<{ id: string }>
  go: (workingCopyId: string) => Promise<void>
}): Promise<SwitchResult> {
  if (!(await input.settle())) {
    return {
      ok: false,
      message: 'Your latest changes are not saved yet, so this page stayed open.',
      handoff: null,
    }
  }
  try {
    const opened = await input.open(input.artifactId, input.pageId)
    await input.go(opened.id)
    return { ok: true, workingCopyId: opened.id }
  } catch (error) {
    const body = errorBody(error)
    const handoff =
      errorCode(error) === 'source_not_markdown'
        ? {
            artifactId: body.artifact_id ?? input.artifactId,
            pageId: body.page_id ?? input.pageId,
          }
        : null
    return { ok: false, message: readableError(error, 'The page did not open.'), handoff }
  }
}

export function creationWarning(error: unknown): string {
  const text = readableError(error, 'The page was not created.')
  return isNetworkError(error)
    ? `${text} It may have been created anyway, so check the page list before trying again.`
    : text
}

const LIST_CAUSES: ReadonlySet<string> = new Set([PAGES_OFF, 'invalid_state', 'not_found'])

export interface ServerLock {
  reason: string
  code: string
  at: number
}

export function shouldRevalidateLock(
  lock: ServerLock | null,
  listLock: string | null,
  listUpdatedAt: number,
  listFailed = false,
): boolean {
  return (
    lock !== null &&
    !listFailed &&
    LIST_CAUSES.has(lock.code) &&
    listLock === null &&
    listUpdatedAt > lock.at
  )
}

export function initialLock(copy: {
  page_id?: string | null
  blocked?: { code: string; message: string } | null
}): ServerLock | null {
  if (!copy.page_id || !copy.blocked) return null
  return { reason: copy.blocked.message, code: copy.blocked.code, at: Date.now() }
}

export async function finishCreation<T extends { id: string }>(input: {
  page: T
  record: (page: T) => void
  refresh: () => Promise<unknown>
  open: (page: T) => Promise<unknown>
  superseded?: () => boolean
}): Promise<unknown> {
  input.record(input.page)
  await input.refresh().catch(() => undefined)
  if (input.superseded?.()) return null
  return input.open(input.page)
}

export function singleFlight<A extends unknown[], T>(
  run: (...args: A) => Promise<T>,
  keyOf: (...args: A) => string,
) {
  const inflight = new Map<string, Promise<T>>()
  return (...args: A): Promise<T> => {
    const key = keyOf(...args)
    const running = inflight.get(key)
    if (running) return running
    const started = run(...args).finally(() => {
      inflight.delete(key)
    })
    inflight.set(key, started)
    return started
  }
}

export type BlockedState = components['schemas']['WorkingCopyBlocked']

export type Revalidation =
  | { cleared: true }
  | { cleared: false; blocked: BlockedState }
  | { cleared: false; blocked: null }

export async function revalidateLock(
  fetchCopy: () => Promise<{ blocked?: BlockedState | null }>,
): Promise<Revalidation> {
  const copy = await fetchCopy()
  if (copy.blocked === null) return { cleared: true }
  if (copy.blocked === undefined) return { cleared: false, blocked: null }
  return { cleared: false, blocked: copy.blocked }
}
