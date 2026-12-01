import { Button } from '@keboola/design'
import { useBlocker, useRouterState } from '@tanstack/react-router'
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { ConfirmAction } from './ConfirmAction'
import { openConnectionEvent } from './ConnectionCard'
import type { QueryLike } from './IndexPage'
import { byUrgency, Note, type NoteItem } from './Note'
import { PageHeader, type PageHeaderProps } from './PageHeader'
import { SideNavPage } from './SideNavPage'
import { StateView } from './StateView'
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
  AppLink,
  AreaNav,
  RestartBanner,
  Review,
  SearchBox,
  SearchResults,
  useOpenTopResult,
  ConfigRow,
  SettingsFrame,
  SettingsPending,
  settingAnchor,
  SettingsConfirmationRequired,
  slug,
  type AreaNavProps,
  type RestartState,
  type SettingItem,
  type SettingsChange,
  type SettingsSearch,
  type SettingsView,
} from './settingsParts'
import './patterns.css'
import { pluralize } from './pluralize'

export interface SettingsAreaProps<T> {
  query: QueryLike<T>
  header: (data: T) => PageHeaderProps
  nav: (data: T) => AreaNavProps
  settings: (data: T) => SettingItem[]
  preview?: (data: T, view: SettingsView) => ReactNode
  notices?: (data: T, revealSetting: (key: string) => void) => NoteItem[]
  readOnly?: string
  connections?: (data: T) => ReactNode
  connectionsFirst?: boolean
  restart?: (data: T) => RestartState
  historyHref?: string
  search?: SettingsSearch<T>
  inUse?: (item: SettingItem, view: SettingsView) => string | undefined
  consequence?: (change: SettingsChange) => string | undefined
  groupNote?: (group: string) => string | undefined
  actions?: (data: T) => ReactNode
  onSave: (changes: SettingsChange[], confirmations: string[]) => Promise<string>
  loading: ReactNode
  failed?: ReactNode
}

type BodyProps<T> = Omit<SettingsAreaProps<T>, 'query' | 'loading' | 'failed'> & { data: T }

const foldId = (i: SettingItem) => `${i.group}|${i.onlyWhen?.text ?? ''}`

function foldLine(items: SettingItem[]): string {
  const n = pluralize(items.length, 'setting')
  const one = items.length === 1
  return `${n} only ${one ? 'applies' : 'apply'} when ${items[0]?.onlyWhen?.text ?? ''}.`
}

function folds(items: SettingItem[]): [string, SettingItem[]][] {
  const out = new Map<string, [string, SettingItem[]]>()
  for (const i of items) {
    const id = foldId(i)
    const entry = out.get(id) ?? [id, []]
    entry[1].push(i)
    out.set(id, entry)
  }
  return [...out.values()]
}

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
  readOnly,
  connections,
  connectionsFirst,
  restart,
  historyHref,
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
  const [unfolded, setUnfolded] = useState<Record<string, boolean>>({})
  const [reviewing, setReviewing] = useState(false)
  const [saving, setSaving] = useState(false)
  const [saveError, setSaveError] = useState<string | null>(null)
  const [confirmations, setConfirmations] = useState<string[]>([])
  const [asked, setAsked] = useState<SettingsConfirmationRequired | null>(null)
  const [saved, setSaved] = useState<string | null>(null)
  const [flash, setFlash] = useState<string | null>(null)
  const [target, setTarget] = useState<{ anchor: string } | null>(null)
  const main = useRef<HTMLDivElement | null>(null)

  const view: SettingsView = (key) => {
    const item = byKey.get(key)
    return item ? currentValue(draft, key, item.value) : null
  }

  const navKey = nav(data).current
  const hash = useRouterState({ select: (s) => s.location.hash })
  const itemsRef = useRef(items)
  itemsRef.current = items
  useEffect(() => {
    setDraft({})
    setQuery('')
    setOpen({})
    setUnfolded({})
    setSaved(null)
  }, [navKey])
  useEffect(() => {
    setTarget({ anchor: hash.replace(/^#/, '') })
  }, [hash, navKey])
  useEffect(() => {
    const anchor = target?.anchor
    if (!anchor || (!anchor.startsWith('setting-') && !anchor.startsWith('card-'))) return
    const item = itemsRef.current.find((i) => settingAnchor(i.key) === anchor)
    if (item && (item.essential === null || item.essential === undefined))
      setOpen((o) => ({ ...o, [item.group]: true }))
    if (item?.onlyWhen) setUnfolded((u) => ({ ...u, [foldId(item)]: true }))
    setQuery('')
    setFlash(anchor)
    let tries = 0
    let timer = 0
    const land = () => {
      const target = document.getElementById(anchor)
      if (!target) {
        if (tries++ < 20) timer = window.setTimeout(land, 100)
        return
      }
      target.dispatchEvent(new CustomEvent(openConnectionEvent))
      target.querySelector('.connection')?.dispatchEvent(new CustomEvent(openConnectionEvent))
      target.scrollIntoView?.({ block: 'center' })
      if (window.matchMedia?.('(pointer: coarse)').matches) return
      timer = window.setTimeout(() => {
        ;(
          target.querySelector<HTMLElement>('input:not([disabled]), textarea:not([disabled])') ??
          target.querySelector<HTMLElement>('button:not([disabled]), [tabindex]')
        )?.focus({ preventScroll: true })
      }, 50)
    }
    timer = window.setTimeout(land, 0)
    return () => window.clearTimeout(timer)
  }, [target])
  useEffect(() => {
    if (!flash) return
    const timer = window.setTimeout(() => setFlash(null), 2400)
    return () => window.clearTimeout(timer)
  }, [flash])
  useEffect(() => setConfirmations([]), [draft])
  useEffect(() => {
    if (!saved) return
    const timer = window.setTimeout(() => setSaved(null), 8000)
    return () => window.clearTimeout(timer)
  }, [saved])

  const isSecret = (i: SettingItem) => i.kind === 'secret' || i.control === 'secret'
  const changes: SettingsChange[] = Object.entries(draft).flatMap(([key, entry]) => {
    const item = byKey.get(key)
    if (!item || entry.invalid) return []
    if (isSecret(item) && !entry.reset && !secretEdited(entry)) return []
    return [{ item, before: item.value, after: entry.value, reset: !!entry.reset }]
  })
  const pageOrder = [...essentials, ...groups.flatMap((g) => advanced.filter((i) => i.group === g))]
  changes.sort((a, b) => pageOrder.indexOf(a.item) - pageOrder.indexOf(b.item))
  const invalidCount = items.filter((item) => draft[item.key]?.invalid).length
  const unsavedCount = changes.length + invalidCount
  const dirty = unsavedCount > 0
  const restartCount = changes.filter((c) => c.item.effect !== 'live').length

  const blocker = useBlocker({
    shouldBlockFn: ({ current, next }) => dirty && !saving && current.pathname !== next.pathname,
    enableBeforeUnload: () => dirty,
    withResolver: true,
  })

  const edit = (item: SettingItem, next: DraftEntry) => {
    if (readOnly) return
    setDraft((d) => withEdit(d, item.key, next, isSecret(item) && !next.reset ? '' : item.value))
  }
  const undo = (key: string) =>
    setDraft((d) => {
      const rest = { ...d }
      delete rest[key]
      return rest
    })

  const save = async (extra: string[] = confirmations) => {
    if (invalidCount || !changes.length) return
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
        <ConfigRow
          item={item}
          entry={draft[item.key]}
          value={value}
          compact={compact}
          lockSaid={!!lockSaid && item.lockedReason === lockSaid}
          readOnly={!!readOnly}
          pending={pendingKeys.has(item.key) && !draft[item.key]}
          inUse={isEmptyValue(value) && !isSecret(item) ? inUse?.(item, view) : undefined}
          onEdit={(next) => edit(item, next)}
          onUndo={() => undo(item.key)}
        />
      </div>
    )
  }

  const folded = (i: SettingItem) => {
    if (!i.onlyWhen) return false
    const ruling = byKey.has(i.onlyWhen.key)
      ? (view(i.onlyWhen.key) ?? byKey.get(i.onlyWhen.key)?.defaultValue ?? null)
      : (i.onlyWhen.current ?? null)
    return !i.onlyWhen.values.some((v) => sameValue(v, ruling)) && !draft[i.key]
  }

  const h = header(data)
  const notes = [...(notices?.(data, (key) => setTarget({ anchor: settingAnchor(key) })) ?? [])]
  if (readOnly) notes.push({ id: 'settings-read-only', tone: 'neutral', title: readOnly })
  const searching = !!search && query.trim() !== ''
  const unsavedIn = (group: string) => advanced.some((i) => i.group === group && draft[i.key])

  return (
    <div className="settings">
      <SideNavPage nav={<AreaNav {...nav(data)} />}>
        <div className="settings__main" ref={main}>
          <PageHeader
            {...h}
            actions={
              <>
                {actions?.(data)}
                {historyHref && (
                  <Button variant="secondary" size="small" asChild>
                    <AppLink href={historyHref}>Change history</AppLink>
                  </Button>
                )}
              </>
            }
          />
          {restartState && <RestartBanner state={restartState} />}
          <Note items={byUrgency(notes)} />
          {search && (
            <div className="settings__toolbar">
              <SearchBox value={query} onChange={setQuery} onSubmit={openTop} />
            </div>
          )}
          {searching && search ? (
            <SearchResults data={data} query={query} search={search} />
          ) : (
            <>
              {connectionsFirst && connections?.(data)}
              {essentials.length > 0 && (
                <SectionCard id="essentials" title="Essentials" meta="What most instances change">
                  {essentials
                    .filter((i) => !folded(i) || unfolded[foldId(i)])
                    .map((i) => rowFor(i))}
                  {preview?.(data, view)}
                </SectionCard>
              )}
              {!connectionsFirst && connections?.(data)}
              {advanced.length > 0 && (
                <SectionCard
                  id="advanced"
                  title="Advanced settings"
                  meta={`${pluralize(advanced.length, 'setting')}. Most instances never change these.`}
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
                            {pluralize(rows.length, 'setting')}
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
                                    variant="secondary"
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
                <Button variant="secondary" size="small" onClick={() => setSaved(null)}>
                  Dismiss
                </Button>
              </p>
            </div>
          )}
          {dirty && (
            <div className="settings__savebar" role="region" aria-label="Unsaved changes">
              <div className="settings__savebar-inner">
                <span>
                  {pluralize(unsavedCount, 'unsaved change')}
                  <span className="settings__savebar-where"> in {h.title}</span>
                  {restartCount > 0 && ` · ${pluralize(restartCount, 'needs', 'need')} a restart`}
                </span>
                <Button variant="secondary" size="small" onClick={() => setDraft({})}>
                  Discard
                </Button>
                <Button
                  size="small"
                  disabledReason={invalidCount ? 'Correct or discard the invalid JSON.' : undefined}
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
      </SideNavPage>
      <Review
        open={reviewing && dirty && !invalidCount && asked === null}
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
        body={`You have ${pluralize(unsavedCount, 'unsaved change')} in ${h.title}. They are lost if you leave.`}
        confirmLabel="Leave"
        busy={false}
        tone="danger"
        onCancel={() => blocker.reset?.()}
        onConfirm={() => blocker.proceed?.()}
      />
    </div>
  )
}

export function SettingsArea<T>({ query, loading, failed, ...rest }: SettingsAreaProps<T>) {
  if (query.isPending) return <SettingsPending label={loading} />
  if (query.isError || query.data === undefined)
    return (
      <SettingsFrame nav={null}>
        {failed ?? <StateView state="failed" message="Couldn't load these settings." />}
      </SettingsFrame>
    )
  return <SettingsAreaBody data={query.data} {...rest} />
}
