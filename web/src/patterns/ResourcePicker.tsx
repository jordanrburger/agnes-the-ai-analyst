import { Badge, Button, Checkbox } from '@keboola/design'
import { X } from '@keboola/design/icons'
import { useQueries } from '@tanstack/react-query'
import { useEffect, useState, type ReactNode } from 'react'
import { DialogShell } from './DialogShell'
import { ChoiceList } from './ChoiceList'
import { KindGlyph, type KindGlyphName } from './KindGlyph'
import { ListSearch, LongList } from './LongList'
import { QUICK_FILTER_THRESHOLD, matchesAllTerms } from './quickFilter'
import { StateView } from './StateView'

export interface PickerItem {
  id: string
  kind: string
  name: string
  meta?: string
  keywords?: string
}

export interface PickerKind {
  key: string
  label: string
  glyph: KindGlyphName
  items?: readonly PickerItem[]
  search?: (term: string) => Promise<PickerItem[]>
}

export interface ResourcePickerProps {
  open: boolean
  title: string
  kinds: readonly PickerKind[]
  noun?: { one: string; other: string }
  unavailable?: (item: PickerItem) => string | null
  footer?: ReactNode
  submitLabel: (count: number) => string
  busyLabel?: string
  empty?: string
  onSubmit: (chosen: PickerItem[]) => Promise<void> | void
  onDismiss: () => void
  source?: string
}

const ALL = '__all__'
const SEARCH_MIN_CHARS = 2
const SETTLE_MS = 250
const ITEMS = { one: 'item', other: 'items' }
const SEARCH_ID = 'resource-picker-search'

export function pickerKey(item: PickerItem): string {
  return `${item.kind}:${item.id}`
}

function useServerSearch(source: string, kinds: readonly PickerKind[], term: string) {
  const [settled, setSettled] = useState('')

  useEffect(() => {
    const timer = window.setTimeout(() => setSettled(term.trim()), SETTLE_MS)
    return () => window.clearTimeout(timer)
  }, [term])

  const queries = useQueries({
    queries: kinds.map((kind) => ({
      queryKey: ['resource-picker', source, kind.key, settled],
      queryFn: () => kind.search?.(settled) ?? Promise.resolve([]),
      enabled: settled.length >= SEARCH_MIN_CHARS,
    })),
  })
  const current = settled === term.trim()
  const ready = current && queries.every((q) => q.isSuccess)
  return {
    items: ready ? queries.flatMap((q) => q.data ?? []) : [],
    active: kinds.length > 0,
    ready,
    failed: current && queries.some((q) => q.isError),
    retry: () => queries.forEach((q) => q.isError && void q.refetch()),
    short: term.trim().length < SEARCH_MIN_CHARS,
  }
}

export function ResourcePicker({
  open,
  title,
  kinds,
  noun = ITEMS,
  unavailable,
  footer,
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
  const kindKey =
    pickedKind !== null && (pickedKind === ALL ? showAll : listed.some((k) => k.key === pickedKind))
      ? pickedKind
      : defaultKind
  const [term, setTerm] = useState('')
  const [chosen, setChosen] = useState<PickerItem[]>([])
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | undefined>()

  const current = kinds.find((kind) => kind.key === kindKey)
  const searchKinds = current?.search
    ? [current]
    : kindKey === ALL
      ? listed.filter((kind) => kind.search)
      : []
  const server = useServerSearch(source, searchKinds, term)
  const glyphOf = (item: PickerItem) =>
    kinds.find((kind) => kind.key === item.kind)?.glyph ?? 'fallback'
  const rows: PickerItem[] = current?.search
    ? server.items
    : kindKey === ALL
      ? listed.flatMap((kind) => kind.items ?? [])
      : [...(current?.items ?? [])]
  const chosenKeys = new Set(chosen.map(pickerKey))

  const close = () => {
    setChosen([])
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

  const kindChoices = [
    ...(showAll
      ? [
          {
            value: ALL,
            title: 'All',
            leading: <KindGlyph kind="library" size={16} />,
            description: count(
              listed.reduce((sum, kind) => sum + (kind.items?.length ?? 0), 0),
              noun,
            ),
          },
        ]
      : []),
    ...listed.map((kind) => ({
      value: kind.key,
      title: kind.label,
      leading: <KindGlyph kind={kind.glyph} size={16} />,
      description: kind.search ? 'Search to find one' : count(kind.items?.length ?? 0, noun),
    })),
  ]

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
      <StateView state="empty" message={`Type at least ${SEARCH_MIN_CHARS} letters to search.`} />
    ) : !server.ready ? (
      <StateView state="loading" message="Searching…" />
    ) : server.items.length === 0 ? (
      <StateView state="nothing_found" message="Nothing matches your search." />
    ) : (
      renderRows(rows)
    )
  ) : (
    <LongList
      rows={rows}
      term={term}
      noun={noun}
      matches={(item, query) =>
        matchesAllTerms(`${item.name} ${item.meta ?? ''} ${item.keywords ?? ''}`, query)
      }
    >
      {(visible, state) =>
        state === 'nothing_found' ? (
          server.active && !server.short && (!server.ready || server.items.length > 0) ? null : (
            <StateView state="nothing_found" message="Nothing matches your search." />
          )
        ) : (
          renderRows(visible)
        )
      }
    </LongList>
  )
  const alsoFound =
    !current?.search && server.active && !server.short ? (
      server.failed ? (
        <StateView
          state="failed"
          message="Searching the larger kinds failed."
          action={
            <Button variant="secondary" onClick={server.retry}>
              Try again
            </Button>
          }
        />
      ) : !server.ready ? (
        <StateView state="loading" message="Searching…" />
      ) : (
        renderRows(server.items)
      )
    ) : null

  function renderRows(items: PickerItem[]) {
    return (
      <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-2 tw:p-0">
        {items.map((item) => {
          const reason = unavailable?.(item) ?? null
          return (
            <li key={pickerKey(item)}>
              <Checkbox
                id={`pick-${pickerKey(item)}`}
                checked={chosenKeys.has(pickerKey(item))}
                disabled={Boolean(reason) || busy}
                description={[item.meta, reason].filter(Boolean).join(' · ') || undefined}
                onCheckedChange={(checked) => toggle(item, checked === true)}
              >
                <span className="tw:inline-flex tw:items-center tw:gap-2">
                  <KindGlyph kind={glyphOf(item)} size={16} />
                  {item.name}
                </span>
              </Checkbox>
            </li>
          )
        })}
      </ul>
    )
  }

  const searchable =
    Boolean(current?.search) || server.active || rows.length > QUICK_FILTER_THRESHOLD || term !== ''

  return (
    <DialogShell
      open={open}
      size="large"
      title={title}
      error={error}
      onDismiss={busy ? () => {} : close}
      initialFocusId={searchable ? SEARCH_ID : undefined}
      actions={
        <>
          <Button variant="invisible" onClick={close} disabled={busy}>
            Cancel
          </Button>
          <Button disabled={chosen.length === 0 || busy} onClick={submit}>
            {busy ? busyLabel : submitLabel(chosen.length)}
          </Button>
        </>
      }
    >
      {listed.length === 0 ? (
        <StateView state="empty" message={empty} />
      ) : (
        <div className="resource-picker">
          {kindChoices.length > 1 && (
            <div className="resource-picker__kinds">
              <ChoiceList
                label="Kind"
                items={kindChoices}
                value={kindKey}
                onChange={(next) => {
                  setKindKey(next)
                  setTerm('')
                }}
              />
            </div>
          )}
          <div className="resource-picker__list">
            {searchable && (
              <ListSearch
                count={current?.search ? server.items.length : rows.length}
                noun={noun}
                value={term}
                onChange={setTerm}
                id={SEARCH_ID}
                placeholder={current?.search ? `Search ${current.label.toLowerCase()}` : undefined}
              />
            )}
            <div className="resource-picker__rows">
              {list}
              {alsoFound}
            </div>
          </div>
        </div>
      )}
      {chosen.length > 0 && (
        <div className="resource-picker__tray" aria-label="Chosen" role="group">
          {chosen.map((item) => (
            <Badge key={pickerKey(item)} variant="tag" color="gray-inverse">
              <span className="tw:inline-flex tw:items-center tw:gap-1">
                <KindGlyph kind={glyphOf(item)} size={12} />
                {item.name}
              </span>
              <Badge.Button
                aria-label={`Remove ${item.name}`}
                disabled={busy}
                onClick={() => toggle(item, false)}
              >
                <X aria-hidden size={12} />
              </Badge.Button>
            </Badge>
          ))}
        </div>
      )}
      {footer}
    </DialogShell>
  )
}

function count(n: number, noun: { one: string; other: string }) {
  return `${n} ${n === 1 ? noun.one : noun.other}`
}
