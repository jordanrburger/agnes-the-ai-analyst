// Archetype: one area of a large settings surface. The few settings most people need sit on
// top as plain controls, connections to other services below, and everything else folded
// into "Advanced settings" by group. Edits stay in a draft for this area only and are saved
// together after a review. Routes compose it with data hooks; see SettingsOverview for the
// page that lists the areas.

import { Button } from '@keboola/design'
import { useBlocker, useRouterState } from '@tanstack/react-router'
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { ConfirmAction } from './ConfirmAction'
import { openConnectionEvent } from './ConnectionCard'
import { DialogShell } from './DialogShell'
import type { QueryLike } from './IndexPage'
import { PageHeader, type PageHeaderProps } from './PageHeader'
import { SectionCard } from './SectionCard'
import {
  currentValue,
  isEmptyValue,
  sameValue,
  secretEdited,
  withEdit,
  type Draft,
  type DraftEntry,
} from './settings'
import {
  AreaNav,
  HistoryList,
  plural,
  RestartBanner,
  Review,
  SearchBox,
  SearchResults,
  useOpenTopResult,
  SettingRow,
  SettingsFrame,
  settingAnchor,
  SettingsConfirmationRequired,
  slug,
  type AreaNavProps,
  type HistoryEntry,
  type RestartState,
  type SettingItem,
  type SettingsChange,
  type SettingsSearch,
  type SettingsView,
} from './settingsParts'
import './patterns.css'

export interface SettingsAreaProps<T> {
  query: QueryLike<T>
  header: (data: T) => PageHeaderProps
  nav: (data: T) => AreaNavProps
  /** This area's settings. Items with `essential` set are shown on top, in that order. */
  settings: (data: T) => SettingItem[]
  /** Shown under the essentials with values as they'd be after saving, e.g. a live preview. */
  preview?: (data: T, view: SettingsView) => ReactNode
  /** Problems the server found in this area that aren't tied to one setting shown here. */
  notices?: (data: T) => { id: string; tone: 'bad' | 'warn'; text: string; action?: ReactNode }[]
  /** Cards for services this area connects to, shown between essentials and advanced. */
  connections?: (data: T) => ReactNode
  restart?: (data: T) => RestartState
  /** Loads this area's change history on demand. */
  history?: () => Promise<HistoryEntry[]>
  search?: SettingsSearch<T>
  /** What an empty value means in practice, e.g. "falls back to the instance name". */
  inUse?: (item: SettingItem, view: SettingsView) => string | undefined
  /** What saving a risky change does, in plain words. */
  consequence?: (change: SettingsChange) => string | undefined
  groupNote?: (group: string) => string | undefined
  actions?: (data: T) => ReactNode
  onSave: (changes: SettingsChange[], confirmations: string[]) => Promise<string>
  loading: ReactNode
  failed?: ReactNode
}

type BodyProps<T> = Omit<SettingsAreaProps<T>, 'query' | 'loading' | 'failed'> & { data: T }

const foldId = (i: SettingItem) => `${i.group}|${i.inactive ? 'unused' : (i.onlyWhen?.text ?? '')}`

/** The line a fold shows: why these settings are out of the way. */
function foldLine(items: SettingItem[]): string {
  const n = plural(items.length, 'setting')
  const one = items.length === 1
  if (items[0]?.inactive) return `${n} ${one ? "isn't" : "aren't"} used by anything today.`
  return `${n} only ${one ? 'applies' : 'apply'} when ${items[0]?.onlyWhen?.text ?? ''}.`
}

/** Folded settings by reason, in the order they first appear; unused ones last. */
function folds(items: SettingItem[]): [string, SettingItem[]][] {
  const out = new Map<string, [string, SettingItem[]]>()
  for (const i of [...items.filter((x) => !x.inactive), ...items.filter((x) => x.inactive)]) {
    const id = foldId(i)
    const entry = out.get(id) ?? [id, []]
    entry[1].push(i)
    out.set(id, entry)
  }
  return [...out.values()]
}

/** A lock reason two or more settings of a group share, said once for the group. */
function sharedLock(rows: SettingItem[]): string | undefined {
  const counts = new Map<string, number>()
  for (const r of rows)
    if (r.lockedReason) counts.set(r.lockedReason, (counts.get(r.lockedReason) ?? 0) + 1)
  return [...counts].find(([, n]) => n > 1)?.[0]
}

function SettingsAreaBody<T>({
  data,
  header,
  nav,
  settings,
  preview,
  notices,
  connections,
  restart,
  history,
  search,
  inUse,
  consequence,
  groupNote,
  actions,
  onSave,
}: BodyProps<T>) {
  const items = useMemo(() => settings(data), [settings, data])
  const byKey = useMemo(() => new Map(items.map((i) => [i.key, i])), [items])
  const essentials = items
    .filter((i) => i.essential !== null && i.essential !== undefined)
    .sort((a, b) => (a.essential ?? 0) - (b.essential ?? 0))
  const advanced = items.filter((i) => i.essential === null || i.essential === undefined)
  const groups = [...new Set(advanced.map((i) => i.group))]

  const [draft, setDraft] = useState<Draft>({})
  const [query, setQuery] = useState('')
  const openTop = useOpenTopResult(data, query, search)
  const [open, setOpen] = useState<Record<string, boolean>>({})
  // Folded settings someone chose to see, by fold (group + condition).
  const [unfolded, setUnfolded] = useState<Record<string, boolean>>({})
  const [reviewing, setReviewing] = useState(false)
  const [saving, setSaving] = useState(false)
  const [saveError, setSaveError] = useState<string | null>(null)
  const [confirmations, setConfirmations] = useState<string[]>([])
  const [asked, setAsked] = useState<SettingsConfirmationRequired | null>(null)
  const [saved, setSaved] = useState<string | null>(null)
  const [historyOpen, setHistoryOpen] = useState(false)
  const [historyEntries, setHistoryEntries] = useState<HistoryEntry[] | null>(null)
  const [historyError, setHistoryError] = useState<string | null>(null)
  const [flash, setFlash] = useState<string | null>(null)
  const main = useRef<HTMLDivElement | null>(null)

  const view: SettingsView = (key) => {
    const item = byKey.get(key)
    return item ? currentValue(draft, key, item.value) : null
  }

  // A link like ".../access#setting-auth-allowed-domain" opens the group holding it and
  // brings it into view, briefly highlighted.
  const navKey = nav(data).current
  const hash = useRouterState({ select: (s) => s.location.hash })
  // Read through a ref: a refetch gives `items` a new identity, which must not re-run the jump.
  const itemsRef = useRef(items)
  itemsRef.current = items
  // A new area starts clean; runs before the link handling below so it can't undo it.
  useEffect(() => {
    setDraft({})
    setQuery('')
    setOpen({})
    setUnfolded({})
    setSaved(null)
    setHistoryEntries(null)
  }, [navKey])
  useEffect(() => {
    const anchor = hash.replace(/^#/, '')
    if (!anchor.startsWith('setting-') && !anchor.startsWith('card-')) return
    const item = itemsRef.current.find((i) => settingAnchor(i.key) === anchor)
    if (item && (item.essential === null || item.essential === undefined))
      setOpen((o) => ({ ...o, [item.group]: true }))
    // A link to a folded setting shows it, whatever the condition.
    if (item?.onlyWhen || item?.inactive) setUnfolded((u) => ({ ...u, [foldId(item)]: true }))
    setQuery('')
    setFlash(anchor)
    // Connection cards load their own data, so the target can appear a moment later:
    // look for it for up to two seconds.
    let tries = 0
    let timer = 0
    const land = () => {
      const target = document.getElementById(anchor)
      if (!target) {
        if (tries++ < 20) timer = window.setTimeout(land, 100)
        return
      }
      // A connection card opens itself when a link lands on it.
      target.dispatchEvent(new CustomEvent(openConnectionEvent))
      target.querySelector('.connection')?.dispatchEvent(new CustomEvent(openConnectionEvent))
      target.scrollIntoView?.({ block: 'center' })
      // On touch screens focusing a field pops the keyboard over what they came to see.
      if (window.matchMedia?.('(pointer: coarse)').matches) return
      // The field itself if there is one, otherwise the first control; after the card opens.
      timer = window.setTimeout(() => {
        ;(
          target.querySelector<HTMLElement>('input:not([disabled]), textarea:not([disabled])') ??
          target.querySelector<HTMLElement>('button:not([disabled]), [tabindex]')
        )?.focus({ preventScroll: true })
      }, 50)
    }
    timer = window.setTimeout(land, 0)
    return () => window.clearTimeout(timer)
  }, [hash, navKey])
  useEffect(() => {
    if (!flash) return
    const timer = window.setTimeout(() => setFlash(null), 2400)
    return () => window.clearTimeout(timer)
  }, [flash])
  // A server confirmation covers the draft it was given for, never a later edit.
  useEffect(() => setConfirmations([]), [draft])
  useEffect(() => {
    if (!saved) return
    const timer = window.setTimeout(() => setSaved(null), 8000)
    return () => window.clearTimeout(timer)
  }, [saved])

  const isSecret = (i: SettingItem) => i.kind === 'secret' || i.control === 'secret'
  const changes: SettingsChange[] = Object.entries(draft).flatMap(([key, entry]) => {
    const item = byKey.get(key)
    if (!item) return []
    if (isSecret(item) && !entry.reset && !secretEdited(entry)) return []
    return [{ item, before: item.value, after: entry.value, reset: !!entry.reset }]
  })
  // Listed in the order the page shows them, not the order they were edited.
  const pageOrder = [...essentials, ...groups.flatMap((g) => advanced.filter((i) => i.group === g))]
  changes.sort((a, b) => pageOrder.indexOf(a.item) - pageOrder.indexOf(b.item))
  const dirty = changes.length > 0
  const restartCount = changes.filter((c) => c.item.effect !== 'live').length

  const blocker = useBlocker({
    shouldBlockFn: ({ current, next }) => dirty && !saving && current.pathname !== next.pathname,
    enableBeforeUnload: () => dirty,
    withResolver: true,
  })

  const edit = (item: SettingItem, next: DraftEntry) =>
    setDraft((d) => withEdit(d, item.key, next, isSecret(item) && !next.reset ? '' : item.value))
  const undo = (key: string) =>
    setDraft((d) => {
      const rest = { ...d }
      delete rest[key]
      return rest
    })

  const save = async (extra: string[] = confirmations) => {
    setSaving(true)
    setSaveError(null)
    try {
      const message = await onSave(changes, extra)
      setDraft({})
      setReviewing(false)
      setConfirmations([])
      setSaved(message)
    } catch (err) {
      if (err instanceof SettingsConfirmationRequired) setAsked(err)
      else setSaveError(err instanceof Error ? err.message : String(err))
    } finally {
      setSaving(false)
    }
  }

  const restartState = restart?.(data)
  const pendingKeys = new Set(restartState?.pending.map((p) => p.key) ?? [])
  const rowFor = (item: SettingItem, compact = false, lockSaid?: string) => {
    const value = currentValue(draft, item.key, item.value)
    const anchor = settingAnchor(item.key)
    return (
      <div key={item.key} className="settings__row-wrap" data-flash={flash === anchor || undefined}>
        <SettingRow
          item={item}
          entry={draft[item.key]}
          value={value}
          compact={compact}
          lockSaid={!!lockSaid && item.lockedReason === lockSaid}
          pending={pendingKeys.has(item.key) && !draft[item.key]}
          inUse={isEmptyValue(value) && !isSecret(item) ? inUse?.(item, view) : undefined}
          onEdit={(next) => edit(item, next)}
          onUndo={() => undo(item.key)}
        />
      </div>
    )
  }

  const loadHistory = () => {
    setHistoryOpen(true)
    if (!history || historyEntries) return
    setHistoryError(null)
    history().then(setHistoryEntries, (err: unknown) =>
      setHistoryError(err instanceof Error ? err.message : 'Could not load the history.'),
    )
  }

  // Folded: the server ignores the setting under the values this draft would save.
  const folded = (i: SettingItem) => {
    if (i.inactive) return true
    if (!i.onlyWhen) return false
    const ruling = view(i.onlyWhen.key) ?? byKey.get(i.onlyWhen.key)?.defaultValue ?? null
    return !i.onlyWhen.values.some((v) => sameValue(v, ruling)) && !draft[i.key]
  }

  const h = header(data)
  const searching = !!search && query.trim() !== ''
  const unsavedIn = (group: string) => advanced.some((i) => i.group === group && draft[i.key])

  return (
    <div className="settings">
      <div className="settings__layout">
        <AreaNav {...nav(data)} />
        <div className="settings__main" ref={main}>
          <PageHeader
            {...h}
            actions={
              <>
                {actions?.(data)}
                {history && (
                  <Button variant="outline" size="small" onClick={loadHistory}>
                    Change history
                  </Button>
                )}
              </>
            }
          />
          {restartState && <RestartBanner state={restartState} />}
          {notices?.(data).map((n) => (
            <div key={n.id} className="settings__banner" data-tone="warn" role="note">
              <span>{n.text}</span>
              {n.action}
            </div>
          ))}
          {search && (
            <div className="settings__toolbar">
              <SearchBox value={query} onChange={setQuery} onSubmit={openTop} />
            </div>
          )}
          {searching && search ? (
            <SearchResults data={data} query={query} search={search} />
          ) : (
            <>
              {essentials.length > 0 && (
                <SectionCard id="essentials" title="Essentials" meta="What most instances change">
                  {essentials.map((i) => rowFor(i))}
                  {preview?.(data, view)}
                </SectionCard>
              )}
              {connections?.(data)}
              {advanced.length > 0 && (
                <SectionCard
                  id="advanced"
                  title="Advanced settings"
                  meta={`${plural(advanced.length, 'setting')}. Most instances never change these.`}
                >
                  {groups.map((group) => {
                    const rows = advanced.filter((i) => i.group === group)
                    const isOpen = !!open[group] || unsavedIn(group)
                    const note = groupNote?.(group)
                    const lock = sharedLock(rows.filter((i) => !folded(i)))
                    return (
                      <details
                        key={group}
                        id={`group-${slug(group)}`}
                        className="settings__group"
                        open={isOpen}
                        onToggle={(e) => {
                          const next = (e.currentTarget as HTMLDetailsElement).open
                          if (next !== isOpen) setOpen((o) => ({ ...o, [group]: next }))
                        }}
                      >
                        <summary>
                          <span>{group}</span>
                          <span className="settings__hint">
                            {plural(rows.length, 'setting')}
                            {unsavedIn(group) && ' · unsaved'}
                          </span>
                        </summary>
                        {note && <p className="settings__group-note">{note}</p>}
                        {isOpen && lock && (
                          <p className="settings__group-note">
                            <strong>Settings marked “Set by the server”:</strong> {lock}
                          </p>
                        )}
                        {isOpen && rows.filter((i) => !folded(i)).map((i) => rowFor(i, true, lock))}
                        {isOpen &&
                          folds(rows.filter(folded)).map(([id, held]) => {
                            const shown = !!unfolded[id]
                            return (
                              <div key={id} className="settings__fold">
                                <p className="settings__fold-line">
                                  <span>{foldLine(held)}</span>
                                  <Button
                                    variant="outline"
                                    size="small"
                                    aria-expanded={shown}
                                    onClick={() => setUnfolded((u) => ({ ...u, [id]: !shown }))}
                                  >
                                    {shown ? 'Hide them' : 'Show them'}
                                  </Button>
                                </p>
                                {shown && held.map((i) => rowFor(i, true))}
                              </div>
                            )
                          })}
                      </details>
                    )
                  })}
                </SectionCard>
              )}
            </>
          )}
          {!dirty && saved && (
            <div className="settings__savebar">
              <p className="settings__savebar-inner" role="status">
                {saved}
                <Button variant="outline" size="small" onClick={() => setSaved(null)}>
                  Dismiss
                </Button>
              </p>
            </div>
          )}
          {dirty && (
            <div className="settings__savebar" role="region" aria-label="Unsaved changes">
              <div className="settings__savebar-inner">
                <span>
                  {plural(changes.length, 'unsaved change')}
                  <span className="settings__savebar-where"> in {h.title}</span>
                  {restartCount > 0 &&
                    ` · ${restartCount} need${restartCount === 1 ? 's' : ''} a restart`}
                </span>
                <Button variant="outline" size="small" onClick={() => setDraft({})}>
                  Discard
                </Button>
                <Button
                  size="small"
                  onClick={() => {
                    setSaveError(null)
                    setReviewing(true)
                  }}
                >
                  Review and save
                </Button>
              </div>
            </div>
          )}
        </div>
      </div>
      <Review
        open={reviewing && dirty && asked === null}
        changes={changes}
        consequence={consequence}
        emptyMeaning={(c, side) =>
          inUse?.(c.item, side === 'after' ? view : (key) => byKey.get(key)?.value ?? null)
        }
        saving={saving}
        error={saveError}
        canRestart={restartState?.canRestart}
        onCancel={() => setReviewing(false)}
        onSave={() => void save()}
      />
      <ConfirmAction
        open={asked !== null}
        title={asked?.title ?? ''}
        body={asked?.body}
        confirmLabel="Confirm and save"
        busyLabel="Saving…"
        busy={saving}
        tone="danger"
        onCancel={() => setAsked(null)}
        onConfirm={() => {
          const next = asked ? [...confirmations, asked.confirmation] : confirmations
          setConfirmations(next)
          setAsked(null)
          void save(next)
        }}
      />
      <ConfirmAction
        open={blocker.status === 'blocked'}
        title="Leave without saving?"
        body={`You have ${plural(changes.length, 'unsaved change')} in ${h.title}. They are lost if you leave.`}
        confirmLabel="Leave"
        busy={false}
        tone="danger"
        onCancel={() => blocker.reset?.()}
        onConfirm={() => blocker.proceed?.()}
      />
      <DialogShell
        open={historyOpen}
        title={`Change history · ${h.title}`}
        onDismiss={() => setHistoryOpen(false)}
        actions={
          <Button variant="outline" onClick={() => setHistoryOpen(false)}>
            Close
          </Button>
        }
      >
        {historyError ? (
          <p className="settings__error" role="alert">
            {historyError}
          </p>
        ) : historyEntries ? (
          <HistoryList entries={historyEntries} />
        ) : (
          <p className="settings__hint">Loading…</p>
        )}
      </DialogShell>
    </div>
  )
}

export function SettingsArea<T>({ query, loading, failed, ...rest }: SettingsAreaProps<T>) {
  if (query.isPending) return <SettingsFrame>{loading}</SettingsFrame>
  if (query.isError || query.data === undefined)
    return <SettingsFrame>{failed ?? loading}</SettingsFrame>
  return <SettingsAreaBody data={query.data} {...rest} />
}
