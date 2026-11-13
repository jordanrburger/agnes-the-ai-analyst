import { Button, Checkbox, Select } from '@keboola/design'
import { Check } from '@keboola/design/icons'
import { useQueries } from '@tanstack/react-query'
import { useEffect, useState, type ReactNode } from 'react'
import { DialogShell } from './DialogShell'
import type { KindGlyphName } from './KindGlyph'
import { KindTile } from './KindTile'
import { ListSearch } from './LongList'
import { QUICK_FILTER_THRESHOLD, matchesAllTerms } from './quickFilter'
import { StateView } from './StateView'

export interface PickerItem {
  id: string
  kind: string
  name: string
  meta?: string
  keywords?: string
}

export interface PickerSearchPage {
  items: PickerItem[]
  nextOffset: number | null
  total: number
}

export interface PickerKind {
  key: string
  label: string
  glyph: KindGlyphName
  items?: readonly PickerItem[]
  search?: (term: string, offset?: number) => Promise<PickerItem[] | PickerSearchPage>
}

export interface ResourcePickerProps {
  open: boolean
  title: string
  kinds: readonly PickerKind[]
  noun?: { one: string; other: string }
  unavailable?: (item: PickerItem) => string | null
  held?: (item: PickerItem) => boolean
  footer?: ReactNode
  lead?: ReactNode | ((chosen: PickerItem[]) => ReactNode)
  submitLabel: (count: number) => string
  busyLabel?: string
  empty?: string
  onSubmit: (chosen: PickerItem[]) => Promise<void> | void
  onDismiss: () => void
  source?: string
}

const ALL = '__all__'
const GROUP_LIMIT = 25
const SEARCH_MIN_CHARS = 2
const SETTLE_MS = 250
const ITEMS = { one: 'item', other: 'items' }
const SEARCH_ID = 'resource-picker-search'

export function pickerKey(item: PickerItem): string {
  return `${item.kind}:${item.id}`
}

function useServerSearch(source: string, kinds: readonly PickerKind[], term: string) {
  const [settled, setSettled] = useState('')
  const [paging, setPaging] = useState<{ term: string; offsets: Record<string, number[]> }>({
    term: '',
    offsets: {},
  })
  useEffect(() => {
    const timer = window.setTimeout(() => setSettled(term.trim()), SETTLE_MS)
    return () => window.clearTimeout(timer)
  }, [term])
  const offsets = paging.term === settled ? paging.offsets : {}
  const pages = kinds.flatMap((kind) =>
    (offsets[kind.key] ?? [0]).map((offset) => ({ kind, offset })),
  )
  const queries = useQueries({
    queries: pages.map(({ kind, offset }) => ({
      queryKey: ['resource-picker', source, kind.key, settled, offset],
      queryFn: async (): Promise<PickerSearchPage> => {
        const result = (await kind.search?.(settled, offset)) ?? []
        return Array.isArray(result)
          ? { items: result, nextOffset: null, total: result.length }
          : result
      },
      enabled: settled.length >= SEARCH_MIN_CHARS,
    })),
  })
  const current = settled === term.trim()
  const firstPages = queries.filter((_query, index) => pages[index]?.offset === 0)
  const ready = current && firstPages.every((query) => query.isSuccess)
  const continuation = kinds.flatMap((kind) => {
    const index = pages.map((page) => page.kind.key).lastIndexOf(kind.key)
    const next = queries[index]?.data?.nextOffset
    return next === null || next === undefined ? [] : [{ key: kind.key, offset: next }]
  })
  return {
    items: ready ? queries.flatMap((query) => query.data?.items ?? []) : [],
    total: ready ? firstPages.reduce((sum, query) => sum + (query.data?.total ?? 0), 0) : 0,
    active: kinds.length > 0,
    ready,
    failed: current && queries.some((query) => query.isError),
    retry: () => queries.forEach((query) => query.isError && void query.refetch()),
    short: term.trim().length < SEARCH_MIN_CHARS,
    loadingMore:
      current && queries.some((query, index) => (pages[index]?.offset ?? 0) > 0 && query.isPending),
    hasMore: continuation.length > 0,
    loadMore: () =>
      setPaging({
        term: settled,
        offsets: Object.fromEntries(
          kinds.map((kind) => [
            kind.key,
            [
              ...new Set([
                ...(offsets[kind.key] ?? [0]),
                ...continuation.filter((next) => next.key === kind.key).map((next) => next.offset),
              ]),
            ],
          ]),
        ),
      }),
  }
}

export function ResourcePicker({
  open,
  title,
  kinds,
  noun = ITEMS,
  unavailable,
  held,
  footer,
  lead,
  submitLabel,
  busyLabel = 'Saving…',
  empty = 'Nothing to choose from yet.',
  onSubmit,
  onDismiss,
  source = title,
}: ResourcePickerProps) {
  const listed = kinds.filter((kind) => (kind.items?.length ?? 0) > 0 || kind.search)
  const showAll = listed.filter((kind) => kind.items?.length).length > 1
  const defaultKind = showAll ? ALL : (listed[0]?.key ?? ALL)
  const [pickedKind, setKindKey] = useState<string | null>(null)
  const [term, setTerm] = useState('')
  const [chosen, setChosen] = useState<PickerItem[]>([])
  const [snapshot, setSnapshot] = useState<PickerItem[] | null>(null)
  const [expanded, setExpanded] = useState<ReadonlySet<string>>(new Set())
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | undefined>()
  useEffect(() => {
    if (!unavailable) return
    setChosen((current) => {
      const available = current.filter((item) => !unavailable(item))
      return available.length === current.length ? current : available
    })
  }, [unavailable])

  const kindKey =
    pickedKind !== null && (pickedKind === ALL ? showAll : listed.some((k) => k.key === pickedKind))
      ? pickedKind
      : defaultKind
  const reviewing = snapshot !== null
  const reasons = new Map<string, string | null>()
  const reasonOf = (item: PickerItem) => {
    const key = pickerKey(item)
    if (!reasons.has(key)) reasons.set(key, unavailable?.(item) ?? null)
    return reasons.get(key) ?? null
  }
  const pickable = (items: readonly PickerItem[]) => items.filter((item) => !reasonOf(item)).length

  const current = reviewing ? undefined : kinds.find((kind) => kind.key === kindKey)
  const searchKinds = reviewing
    ? []
    : current?.search
      ? [current]
      : kindKey === ALL
        ? listed.filter((kind) => kind.search)
        : []
  const server = useServerSearch(source, searchKinds, term)
  const kindOf = (item: PickerItem) => kinds.find((kind) => kind.key === item.kind)
  const rows: PickerItem[] =
    snapshot ??
    (current?.search
      ? server.items
      : kindKey === ALL
        ? listed.flatMap((kind) => kind.items ?? [])
        : [...(current?.items ?? [])])
  const chosenKeys = new Set(chosen.map(pickerKey))

  const close = () => {
    setChosen([])
    setSnapshot(null)
    setExpanded(new Set())
    setTerm('')
    setError(undefined)
    setKindKey(null)
    onDismiss()
  }
  const toggle = (item: PickerItem, on: boolean) =>
    setChosen((now) =>
      on ? [...now, item] : now.filter((other) => pickerKey(other) !== pickerKey(item)),
    )
  const submit = async () => {
    setBusy(true)
    setError(undefined)
    try {
      await onSubmit(chosen.filter((item) => !unavailable?.(item)))
      close()
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : String(failure))
    } finally {
      setBusy(false)
    }
  }

  const query = term.trim()
  const grouped = reviewing || kindKey === ALL
  const seen = new Set<string>()
  const unique = (items: readonly PickerItem[]) =>
    items.filter((item) => {
      const key = pickerKey(item)
      if (seen.has(key)) return false
      seen.add(key)
      return true
    })
  const matched = current?.search
    ? unique(rows)
    : unique([
        ...(query
          ? rows.filter((item) =>
              matchesAllTerms(`${item.name} ${item.meta ?? ''} ${item.keywords ?? ''}`, query),
            )
          : rows),
        ...(kindKey === ALL && !reviewing && server.ready ? server.items : []),
      ])
  const ordered = (items: readonly PickerItem[]) =>
    reviewing
      ? [...items]
      : [...items.filter((item) => !reasonOf(item)), ...items.filter((item) => reasonOf(item))]
  const groups = (
    grouped
      ? kinds.map((kind) => ({
          key: kind.key,
          label: kind.label,
          items: ordered(matched.filter((item) => item.kind === kind.key)),
        }))
      : [{ key: kindKey, label: current?.label ?? '', items: ordered(matched) }]
  ).filter((group) => group.items.length > 0)
  const searching = !reviewing && kindKey === ALL && server.active && !server.short
  const waiting = searching && !server.ready && !server.failed

  const allItems = listed.flatMap((kind) => kind.items ?? [])
  const total = pickable(allItems)
  const kindMenu = listed.length > 1
  const searchable =
    listed.some((kind) => kind.search) || allItems.length > QUICK_FILTER_THRESHOLD || term !== ''
  const toolbar = searchable || kindMenu
  const firstOpen = rows.find((item) => !reasonOf(item))
  const kindOptions = [
    ...(showAll ? [{ value: ALL, label: `All kinds · ${total}` }] : []),
    ...listed.map((kind) => ({
      value: kind.key,
      label: kind.search ? kind.label : `${kind.label} · ${pickable(kind.items ?? [])}`,
    })),
  ]
  const leadNode = typeof lead === 'function' ? lead(chosen) : lead
  const navItems = [
    ...(showAll
      ? [
          {
            value: ALL,
            label: 'All',
            count: total as number | null,
            tile: <KindTile kind="library" size={20} />,
          },
        ]
      : []),
    ...listed.map((kind) => ({
      value: kind.key,
      label: kind.label,
      count: kind.search ? null : pickable(kind.items ?? []),
      tile: <KindTile kind={kind.glyph} size={20} />,
    })),
  ]

  function firstRow() {
    document
      .querySelector<HTMLElement>('.resource-picker__rows button[role="checkbox"]:not(:disabled)')
      ?.focus()
  }

  function renderRow(item: PickerItem) {
    const reason = reasonOf(item)
    const label = kindOf(item)?.label
    const meta = [item.meta === label ? null : item.meta, reason].filter(Boolean).join(' · ')
    const name = (
      <span className="resource-picker__name">
        <KindTile kind={kindOf(item)?.glyph ?? 'fallback'} size={24} />
        <span className="resource-picker__text">
          <span className="resource-picker__title">{item.name}</span>
          {meta && <span className="resource-picker__meta">{meta}</span>}
        </span>
      </span>
    )
    if (reason) {
      return (
        <li key={pickerKey(item)} className="resource-picker__row resource-picker__row--off">
          <span className="resource-picker__slot" aria-hidden="true">
            {held?.(item) === true && <Check size={14} />}
          </span>
          {name}
        </li>
      )
    }
    return (
      <li key={pickerKey(item)} className="resource-picker__row">
        <Checkbox
          id={`pick-${pickerKey(item)}`}
          checked={chosenKeys.has(pickerKey(item))}
          disabled={busy}
          onCheckedChange={(checked) => toggle(item, checked === true)}
        >
          {name}
        </Checkbox>
      </li>
    )
  }

  const list = current?.search ? (
    server.failed ? (
      <StateView
        state="failed"
        message="The search failed."
        action={
          <Button variant="secondary" onClick={server.retry}>
            Try again
          </Button>
        }
      />
    ) : server.short ? (
      <p className="resource-picker__hint">
        Type at least {SEARCH_MIN_CHARS} letters to search {current.label.toLowerCase()}.
      </p>
    ) : !server.ready ? (
      <StateView state="loading" message="Searching…" />
    ) : server.items.length === 0 ? (
      <StateView state="nothing_found" message="Nothing matches your search." />
    ) : null
  ) : groups.length === 0 && !waiting && !server.failed ? (
    <StateView
      state={query ? 'nothing_found' : 'empty'}
      message={query ? 'Nothing matches your search.' : empty}
    />
  ) : null

  return (
    <DialogShell
      open={open}
      size="large"
      title={title}
      error={error}
      onDismiss={busy ? () => {} : close}
      onEscape={() => {
        if (document.activeElement?.id !== SEARCH_ID || !term) return false
        setTerm('')
        return true
      }}
      initialFocusId={
        searchable ? SEARCH_ID : firstOpen ? `pick-${pickerKey(firstOpen)}` : undefined
      }
      actions={
        <>
          {leadNode && <div className="resource-picker__lead">{leadNode}</div>}
          <Button variant="invisible" onClick={close} disabled={busy}>
            Cancel
          </Button>
          <Button
            disabled={chosen.length === 0 || busy}
            disabledReason={chosen.length === 0 ? 'Tick at least one first.' : undefined}
            onClick={submit}
          >
            {busy ? busyLabel : submitLabel(chosen.length)}
          </Button>
        </>
      }
    >
      {listed.length === 0 ? (
        <StateView state="empty" message={empty} />
      ) : (
        <div className={kindMenu ? 'resource-picker resource-picker--kinds' : 'resource-picker'}>
          {kindMenu && (
            <nav className="resource-picker__nav" aria-label="Kind">
              {navItems.map((entry) => (
                <button
                  key={entry.value}
                  type="button"
                  className="resource-picker__nav-item"
                  aria-current={!reviewing && kindKey === entry.value ? 'true' : undefined}
                  onClick={() => {
                    setSnapshot(null)
                    setKindKey(entry.value)
                  }}
                >
                  {entry.tile}
                  <span className="resource-picker__nav-label">{entry.label}</span>
                  {entry.count !== null && (
                    <span className="resource-picker__nav-count">{entry.count}</span>
                  )}
                </button>
              ))}
              <hr className="resource-picker__nav-sep" />
              <button
                type="button"
                className="resource-picker__nav-item"
                aria-current={reviewing ? 'true' : undefined}
                disabled={!reviewing && chosen.length === 0}
                onClick={() => setSnapshot(reviewing ? null : chosen)}
              >
                <KindTile kind="group" size={20}>
                  <Check size={12} />
                </KindTile>
                <span className="resource-picker__nav-label">Selected</span>
                <span className="resource-picker__nav-count">{chosen.length}</span>
              </button>
            </nav>
          )}
          <div className="resource-picker__main">
            {toolbar && (
              <div className="resource-picker__tools">
                {searchable && (
                  <div
                    className="resource-picker__search"
                    onKeyDown={(event) => {
                      if (event.key !== 'ArrowDown') return
                      event.preventDefault()
                      firstRow()
                    }}
                  >
                    <ListSearch
                      count={current?.search ? server.items.length : pickable(rows)}
                      noun={noun}
                      value={term}
                      onChange={setTerm}
                      id={SEARCH_ID}
                      placeholder={
                        current?.search ? `Search ${current.label.toLowerCase()}` : undefined
                      }
                    />
                  </div>
                )}
                {kindMenu && (
                  <div className="resource-picker__compact">
                    <div className="resource-picker__kind">
                      <Select
                        aria-label="Kind"
                        items={kindOptions}
                        value={kindKey}
                        disabled={reviewing}
                        onValueChange={(next) => next && setKindKey(next)}
                      />
                    </div>
                    <Button
                      variant={reviewing ? 'secondary' : 'invisible'}
                      size="small"
                      aria-pressed={reviewing}
                      disabled={!reviewing && chosen.length === 0}
                      onClick={() => setSnapshot(reviewing ? null : chosen)}
                    >
                      Selected {chosen.length}
                    </Button>
                  </div>
                )}
              </div>
            )}
            <div className="resource-picker__rows">
              {list ??
                groups.map((group) => {
                  const available = pickable(group.items)
                  const capped =
                    !query && !expanded.has(group.key) && group.items.length > GROUP_LIMIT
                  return (
                    <div
                      key={group.key}
                      className="resource-picker__group"
                      role="group"
                      aria-label={group.label}
                    >
                      {grouped && (
                        <p className="resource-picker__label">
                          {group.label}
                          {available > 0 && (
                            <span className="resource-picker__count">{available}</span>
                          )}
                        </p>
                      )}
                      <ul className="resource-picker__list">
                        {(capped ? group.items.slice(0, GROUP_LIMIT) : group.items).map(renderRow)}
                      </ul>
                      {capped && (
                        <div className="resource-picker__more">
                          <Button
                            variant="invisible"
                            size="small"
                            onClick={() => setExpanded((now) => new Set(now).add(group.key))}
                          >
                            Show all {group.items.length}
                          </Button>
                        </div>
                      )}
                    </div>
                  )
                })}
              {searching && server.failed && (
                <StateView
                  state="failed"
                  message="Searching the larger kinds failed."
                  action={
                    <Button variant="secondary" onClick={server.retry}>
                      Try again
                    </Button>
                  }
                />
              )}
              {waiting && <StateView state="loading" message="Searching…" />}
              {server.ready && (server.hasMore || server.loadingMore) && (
                <Button
                  variant="secondary"
                  disabled={server.loadingMore || busy}
                  onClick={server.loadMore}
                >
                  {server.loadingMore
                    ? 'Loading…'
                    : `Load more results (${server.items.length} of ${server.total})`}
                </Button>
              )}
            </div>
          </div>
        </div>
      )}
      {footer}
    </DialogShell>
  )
}
