import { Button } from '@keboola/design'
import { DropdownMenu } from '../../patterns/DropdownMenu'
import { ChevronDown } from '@keboola/design/icons'
import { useEffect, useRef, useState, useSyncExternalStore } from 'react'
import { dayAndClock, relativeAgo, type NoteAction, type NoteItem } from '../../patterns'
import {
  LiveData,
  connectHref,
  contactHref,
  progressText,
  type LiveDataDeps,
  type LiveDataState,
} from './liveData'
import type { PreparedMark } from '../prepared-numbers/viewer'

const IDLE: LiveDataState = {
  status: null,
  failure: 'none',
  progress: null,
  refresh: 'idle',
  cadenceUntil: null,
}

const noop = () => () => undefined
const idle = () => IDLE

export interface LiveDataHandle {
  state: LiveDataState
  controller: LiveData | null
}

export function useLiveData(context: string | null, deps: LiveDataDeps): LiveDataHandle {
  const depsRef = useRef(deps)
  depsRef.current = deps
  const [controller, setController] = useState<LiveData | null>(null)
  useEffect(() => {
    if (context === null) {
      setController(null)
      return
    }
    const next = new LiveData({
      readStatus: (signal) => depsRef.current.readStatus(signal),
      readProgress: (signal) => depsRef.current.readProgress(signal),
      post: (message) => depsRef.current.post(message),
      visible: depsRef.current.visible,
      now: depsRef.current.now,
    })
    setController(next)
    next.start()
    const onFocus = () => next.focus()
    window.addEventListener('focus', onFocus)
    document.addEventListener('visibilitychange', onFocus)
    return () => {
      window.removeEventListener('focus', onFocus)
      document.removeEventListener('visibilitychange', onFocus)
      next.dispose()
      setController((prev) => (prev === next ? null : prev))
    }
  }, [context])
  const state = useSyncExternalStore(
    controller?.subscribe ?? noop,
    controller?.snapshot ?? idle,
    controller?.snapshot ?? idle,
  )
  return { state, controller }
}

function ago(at: string | null | undefined): string {
  return at ? `${relativeAgo(at)} (${dayAndClock(at)})` : 'a while ago'
}

function joinNames(names: string[]): string {
  return names.length < 2
    ? names.join('')
    : `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`
}

function datedAt(state: LiveDataState): string | null {
  const s = state.status
  if (!s || s.mode !== 'viewer' || s.held || !s.oldest_as_of) return null
  return s.as_of_due || (s.failed_updates ?? []).length ? s.oldest_as_of : null
}

export function freshnessText(state: LiveDataState): string | null {
  const s = state.status
  if (!s || s.mode === 'none' || s.held) return null
  const dated = datedAt(state)
  if (dated) {
    const failed = (s.failed_updates ?? []).length ? ' The last update failed.' : ''
    return `Numbers as of ${ago(dated)}.${failed}`
  }
  const at = (s.mode === 'viewer' && s.oldest_as_of) || s.oldest_refreshed_at || s.refreshed_at
  if (!at) return null
  return `Data updated ${ago(at)}${s.mode === 'viewer' && s.reader === 'self' ? ' — computed for you' : ''}`
}

const BUSY = ['checking', 'waiting', 'running', 'confirming']

function cadence(until: string | null): string {
  return until
    ? `Next refresh available at ${dayAndClock(until)} — the author limits how often this data is refreshed.`
    : 'The author limits how often this data is refreshed.'
}

function facts(state: LiveDataState): string[] {
  const s = state.status
  const out: string[] = []
  if (s && !s.held) {
    if (s.incomplete) out.push('Numbers may be incomplete.')
    if (s.stale) out.push('Some numbers are from an earlier refresh.')
    if (s.mode === 'viewer' && (s.withheld ?? []).length)
      out.push(`Numbers not shown for ${joinNames(s.withheld ?? [])}.`)
    if (s.mode === 'viewer' && (s.not_computed ?? []).length && !BUSY.includes(state.refresh))
      out.push(`No numbers yet for ${joinNames(s.not_computed ?? [])}.`)
  }
  const progress = state.progress ? progressText(state.progress) : null
  if (progress) out.push(progress)
  if (state.refresh === 'cadence') out.push(cadence(state.cadenceUntil))
  else if (state.refresh === 'waiting' || state.refresh === 'confirming')
    out.push('Refreshing data… Waiting for confirmation.')
  else if (state.refresh === 'running') out.push('Refreshing data…')
  else if (state.refresh === 'unconfirmed')
    out.push('The refresh isn’t confirmed yet. The numbers update when it finishes.')
  else if (s && !s.held && !s.can_refresh && s.next_allowed_at && s.reader === 'self')
    out.push(cadence(s.next_allowed_at))
  return out
}

export function DataMark({
  state,
  prepared = null,
  onRefresh,
  onRetry,
}: {
  state: LiveDataState
  prepared?: PreparedMark | null
  onRefresh: () => void
  onRetry: () => void
}) {
  const s = state.status
  if (!s) {
    if (state.failure !== 'unavailable') return null
    return (
      <DropdownMenu>
        <DropdownMenu.Trigger asChild>
          <Button type="button" variant="invisible" size="small">
            Data status unavailable
            <ChevronDown aria-hidden size={14} />
          </Button>
        </DropdownMenu.Trigger>
        <DropdownMenu.Content align="start">
          <DropdownMenu.Label>Live data status couldn’t be checked.</DropdownMenu.Label>
          <DropdownMenu.Item onSelect={onRetry}>Try again</DropdownMenu.Item>
        </DropdownMenu.Content>
      </DropdownMenu>
    )
  }
  if (s.mode === 'none') return null
  const fresh = freshnessText(state)
  const busy = BUSY.includes(state.refresh)
  const dated = datedAt(state)
  const self = s.mode !== 'viewer' || s.reader === 'self'
  const label = s.held
    ? 'Live data is not shown yet'
    : busy
      ? 'Refreshing data…'
      : dated
        ? `Numbers as of ${relativeAgo(dated)}`
        : s.refreshed_at || s.oldest_refreshed_at
          ? `Updated ${relativeAgo((s.mode === 'viewer' && s.oldest_as_of) || s.oldest_refreshed_at || s.refreshed_at)}`
          : 'Live data'
  return (
    <DropdownMenu>
      <DropdownMenu.Trigger asChild>
        <Button
          type="button"
          variant="invisible"
          size="small"
          aria-label={`${fresh ?? label}. Data`}
        >
          {label}
          <ChevronDown aria-hidden size={14} />
        </Button>
      </DropdownMenu.Trigger>
      <DropdownMenu.Content align="start">
        {fresh && <DropdownMenu.Label>{fresh}</DropdownMenu.Label>}
        {s.reader === 'view_as' && (
          <DropdownMenu.Label>Viewing as another person · read-only</DropdownMenu.Label>
        )}
        {facts(state).map((fact) => (
          <DropdownMenu.Label key={fact}>{fact}</DropdownMenu.Label>
        ))}
        {prepared?.facts.map((fact) => (
          <DropdownMenu.Label key={fact}>{fact}</DropdownMenu.Label>
        ))}
        {!s.held && self && (
          <DropdownMenu.Item
            disabled={busy || !s.can_refresh}
            title={!busy && !s.can_refresh ? cadence(s.next_allowed_at ?? null) : undefined}
            onSelect={onRefresh}
          >
            {busy ? 'Refreshing data…' : 'Refresh data'}
          </DropdownMenu.Item>
        )}
        {prepared?.action && (
          <DropdownMenu.Item onSelect={prepared.action.onSelect}>
            {prepared.action.label}
          </DropdownMenu.Item>
        )}
      </DropdownMenu.Content>
    </DropdownMenu>
  )
}

export interface LiveNoteActions {
  brand: string
  onReload: () => void
  supportHref: string | null
}

export function heldItems(state: LiveDataState, on: LiveNoteActions): NoteItem[] {
  const s = state.status
  const items: NoteItem[] = []
  if (s?.held) {
    const mail = contactHref(s.contact?.owner_email)
    const actions: NoteAction[] = []
    if (mail) actions.push({ label: 'Contact the author', href: mail })
    if (s.contact?.support && on.supportHref)
      actions.push({ label: `${on.brand} support`, href: on.supportHref })
    items.push({
      id: 'data-held',
      tone: 'warn',
      title: 'Live data is not shown yet.',
      detail: [s.held.message, s.readers_note].filter(Boolean).join(' '),
      action: actions[0],
      secondary: actions[1],
    })
  }
  if (s?.frame.state === 'disconnected')
    items.push({
      id: 'data-disconnected',
      tone: 'warn',
      title: 'Live data disconnected.',
      detail: 'Reload this page to reconnect live data.',
      action: { label: 'Reload', onClick: on.onReload },
    })
  return items
}

type Refusal = NonNullable<LiveDataState['status']>['refusals'][number]

function distinctRefusals(refusals: readonly Refusal[]): Refusal[] {
  const bySource = new Map<string, Refusal>()
  for (const refusal of refusals) {
    const key = `${refusal.kind}\u0000${refusal.source_id || refusal.source || ''}`
    const seen = bySource.get(key)
    if (!seen) bySource.set(key, refusal)
    else if (
      refusal.refreshed_at &&
      (!seen.refreshed_at || refusal.refreshed_at < seen.refreshed_at)
    )
      bySource.set(key, { ...seen, refreshed_at: refusal.refreshed_at })
  }
  return [...bySource.values()]
}

export function liveItems(state: LiveDataState, on: LiveNoteActions): NoteItem[] {
  const items = heldItems(state, on)
  if (state.failure === 'signed_out' || state.failure === 'forbidden')
    items.push({
      id: 'data-session',
      tone: 'warn',
      title: 'Live data status isn’t available any more.',
      detail:
        state.failure === 'signed_out'
          ? 'Your session ended. Reload the page to sign in again.'
          : 'You no longer have access to this data.',
      action: { label: 'Reload', onClick: () => window.location.reload() },
    })
  const s = state.status
  if (s && !s.held) {
    for (const [index, refusal] of distinctRefusals(s.refusals ?? []).entries()) {
      const source = refusal.source || 'the source'
      const connect = refusal.kind === 'needs_connection' ? connectHref(refusal.source_id) : null
      const title =
        refusal.kind === 'needs_connection'
          ? `Connect ${source} to see these numbers.`
          : refusal.kind === 'budget_exhausted'
            ? `Daily limit reached${refusal.refreshed_at ? `; showing numbers from ${dayAndClock(refusal.refreshed_at)}` : ''}.`
            : `No access to ${source} for these numbers.`
      items.push({
        id: `data-refusal-${index}`,
        tone: 'warn',
        title,
        action: connect ? { label: `Connect ${source}`, href: connect, external: true } : undefined,
      })
    }
    const missing = s.missing_columns ?? []
    if (missing.length)
      items.push({
        id: 'data-missing-columns',
        tone: 'warn',
        title: 'Some numbers are not verified.',
        detail: `Input columns missing in every row: ${missing
          .map(({ query, column }) => (query ? `${column} (${query})` : column))
          .join(', ')}. Ask the query's owner to check its inputs.`,
      })
    if (s.last_error)
      items.push({
        id: 'data-error',
        tone: 'warn',
        title: s.last_error.query
          ? `Last refresh of ${s.last_error.query} reported: ${s.last_error.message}`
          : `Last refresh reported: ${s.last_error.message}`,
      })
  }
  if (state.refresh === 'not_started')
    items.push({
      id: 'data-refresh',
      tone: 'warn',
      title: 'The refresh did not start.',
      detail: 'Reload the document and try again.',
      action: { label: 'Reload', onClick: on.onReload },
    })
  else if (state.refresh === 'failed')
    items.push({ id: 'data-refresh', tone: 'warn', title: 'The refresh failed.' })
  return items
}
