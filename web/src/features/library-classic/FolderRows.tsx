import { Button } from '@keboola/design'
import { useQueries } from '@tanstack/react-query'
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { AppLink, StateView } from '../../patterns'
import { KEYS, type LibraryClient } from './api'
import { childEntries, isFolder, type Entry } from './types'

export const SEARCH_DEBOUNCE_MS = 250

export function useDebounced<T>(value: T, ms: number = SEARCH_DEBOUNCE_MS): T {
  const [settled, setSettled] = useState(value)
  useEffect(() => {
    const timer = window.setTimeout(() => setSettled(value), ms)
    return () => window.clearTimeout(timer)
  }, [value, ms])
  return settled
}

export const FOLDER_FETCH_BATCH = 4
const NESTED_INDENT = { paddingInlineStart: 40 } as const

export interface FolderRowsOptions {
  client: LibraryClient
  folders: Entry[]
  initiallyOpen?: string
  term: string
  formats: readonly string[]
  autoOpen: boolean
}

export interface FolderRows {
  isOpen: (entry: Entry) => boolean
  toggle: (entry: Entry) => void
  nested: (entry: Entry) => { rows: Entry[]; after?: ReactNode } | undefined
  childOf: (key: string) => Entry | undefined
}

const hasFormat = (entry: Entry, formats: readonly string[]) =>
  formats.length === 0 || entry.page.format_keys.some((format) => formats.includes(format))

export function useFolderRows({
  client,
  folders,
  initiallyOpen,
  term,
  formats,
  autoOpen,
}: FolderRowsOptions): FolderRows {
  const [opened, setOpened] = useState<ReadonlySet<string>>(new Set())
  const consumed = useRef<string | undefined>(undefined)
  useEffect(() => {
    if (initiallyOpen === undefined || consumed.current === initiallyOpen) return
    const start = folders.find((f) => f.id === initiallyOpen)
    if (!start) return
    consumed.current = initiallyOpen
    setOpened((prev) => new Set(prev).add(start.key))
  }, [initiallyOpen, folders])
  const needle = useDebounced(term.trim())
  const searching = autoOpen && needle !== ''
  const folderList = useMemo(() => folders.filter(isFolder), [folders])
  const open = useMemo(
    () => folderList.filter((f) => searching || opened.has(f.key)),
    [folderList, searching, opened],
  )
  const [budget, setBudget] = useState(FOLDER_FETCH_BATCH)
  useEffect(() => setBudget(FOLDER_FETCH_BATCH), [needle, autoOpen])
  const queue = useMemo(() => {
    let admitted = 0
    return new Set(
      open.flatMap((folder) => {
        if (opened.has(folder.key)) return [folder.key]
        admitted += 1
        return admitted <= budget ? [folder.key] : []
      }),
    )
  }, [open, opened, budget])
  const results = useQueries({
    queries: open.map((folder) => ({
      queryKey: KEYS.folderRows(folder.id, needle),
      queryFn: () => client.folderPeek(folder.id, needle),
      enabled: queue.has(folder.key),
    })),
  })
  const idle = results.every((result) => !result.isFetching)
  useEffect(() => {
    if (idle && budget < open.length) setBudget((current) => current + FOLDER_FETCH_BATCH)
  }, [idle, budget, open.length])
  const byKey = useMemo(() => {
    const map = new Map<string, (typeof results)[number]>()
    open.forEach((folder, index) => map.set(folder.key, results[index]!))
    return map
  }, [open, results])
  const children = useMemo(() => {
    const map = new Map<string, Entry[]>()
    for (const folder of open) {
      const data = byKey.get(folder.key)?.data
      if (!data) continue
      map.set(
        folder.key,
        childEntries(folder, data.files).filter((child) => hasFormat(child, formats)),
      )
    }
    return map
  }, [open, byKey, formats])
  const registry = useMemo(() => {
    const map = new Map<string, Entry>()
    for (const list of children.values()) for (const child of list) map.set(child.key, child)
    return map
  }, [children])

  return {
    isOpen: (entry) => searching || opened.has(entry.key),
    toggle: (entry) =>
      setOpened((prev) => {
        const next = new Set(prev)
        if (next.has(entry.key)) next.delete(entry.key)
        else next.add(entry.key)
        return next
      }),
    childOf: (key) => registry.get(key),
    nested: (entry) => {
      const result = byKey.get(entry.key)
      if (!result) return undefined
      if (result.isPending) {
        return { rows: [], after: <StateView state="loading" message="Loading files" /> }
      }
      if (result.isError) {
        return {
          rows: [],
          after: (
            <StateView
              state="failed"
              message="The files could not be loaded."
              action={
                <Button
                  type="button"
                  variant="secondary"
                  size="small"
                  onClick={() => void result.refetch()}
                >
                  Try again
                </Button>
              }
            />
          ),
        }
      }
      const rows = children.get(entry.key) ?? []
      const { hidden, total } = result.data
      const slug = entry.page.slug
      const matching = needle !== '' && !result.data.peeked
      const href = `/library/${encodeURIComponent(slug)}${matching ? `?q=${encodeURIComponent(needle)}` : ''}#files-section`
      if (hidden > 0)
        return {
          rows,
          after: (
            <span style={NESTED_INDENT}>
              <AppLink href={href} className="tw:text-sm tw:font-medium">
                {matching ? `Browse all ${total} matching files →` : `Browse all ${total} files →`}
              </AppLink>
            </span>
          ),
        }
      if (rows.length === 0)
        return {
          rows,
          after: (
            <span className="tw:text-sm tw:text-muted-foreground" style={NESTED_INDENT}>
              {total === 0 ? 'This folder is empty.' : 'No files here match the filters.'}
            </span>
          ),
        }
      return { rows }
    },
  }
}
