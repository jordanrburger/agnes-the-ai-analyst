import { Button, DropdownMenu } from '@keboola/design'
import { ChevronDown } from '@keboola/design/icons'
import { useEffect, useRef, useState, useSyncExternalStore } from 'react'
import {
  Note,
  byUrgency,
  dayAndClock,
  relativeAgo,
  type NoteAction,
  type NoteItem,
} from '../../patterns'
import {
  LiveData,
  connectHref,
  contactHref,
  progressText,
  type LiveDataDeps,
  type LiveDataState,
} from './liveData'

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

export function freshnessText(state: LiveDataState): string | null {
  const s = state.status
  if (!s || s.mode === 'none' || s.held) return null
  const at = s.oldest_refreshed_at || s.refreshed_at
  if (!at) return null
  return `Data updated ${ago(at)}${s.mode === 'viewer' && s.reader === 'self' ? ' — computed for you' : ''}`
}

function cadence(until: string | null): string {
  return until
    ? `Next refresh available at ${dayAndClock(until)} — the author limits how often this data is refreshed.`
    : 'The author limits how often this data is refreshed.'
}

export function DataMark({ state, onRefresh }: { state: LiveDataState; onRefresh: () => void }) {
  const s = state.status
  if (!s || s.mode === 'none') return null
  const fresh = freshnessText(state)
  const busy = ['checking', 'waiting', 'running', 'confirming'].includes(state.refresh)
  const self = s.mode !== 'viewer' || s.reader === 'self'
  const label = s.held
    ? 'Live data is not shown yet'
    : busy
      ? 'Refreshing data…'
      : s.refreshed_at || s.oldest_refreshed_at
        ? `Updated ${relativeAgo(s.oldest_refreshed_at || s.refreshed_at)}`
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
        {!s.held && self && (
          <DropdownMenu.Item disabled={busy} onSelect={onRefresh}>
            {busy ? 'Refreshing data…' : 'Refresh data'}
          </DropdownMenu.Item>
        )}
        {!s.held && self && !s.can_refresh && s.next_allowed_at && (
          <DropdownMenu.Label>{cadence(s.next_allowed_at)}</DropdownMenu.Label>
        )}
      </DropdownMenu.Content>
    </DropdownMenu>
  )
}

export interface LiveNoteActions {
  brand: string
  onReload: () => void
  onRetry: () => void
}

export function heldItems(state: LiveDataState, on: LiveNoteActions): NoteItem[] {
  const s = state.status
  const items: NoteItem[] = []
  if (s?.held) {
    const mail = contactHref(s.contact?.owner_email)
    const actions: NoteAction[] = []
    if (mail) actions.push({ label: 'Contact the author', href: mail })
    if (s.contact?.support) actions.push({ label: `${on.brand} support`, href: '/' })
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
  if (state.failure === 'unavailable')
    items.push({
      id: 'data-unavailable',
      tone: 'neutral',
      title: 'Live data status couldn’t be checked.',
      action: { label: 'Try again', onClick: on.onRetry },
    })
  const s = state.status
  if (s && !s.held) {
    for (const [index, refusal] of (s.refusals ?? []).entries()) {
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
    if (s.last_error)
      items.push({
        id: 'data-error',
        tone: 'warn',
        title: s.last_error.query
          ? `Last refresh of ${s.last_error.query} reported: ${s.last_error.message}`
          : `Last refresh reported: ${s.last_error.message}`,
      })
    const notes = [
      s.incomplete ? 'Numbers may be incomplete.' : null,
      s.stale ? 'Some numbers are from an earlier refresh.' : null,
      s.truncated ? 'A result hit its row limit and is truncated.' : null,
    ].filter((x): x is string => x !== null)
    if (notes.length) items.push({ id: 'data-quality', tone: 'neutral', title: notes.join(' ') })
  }
  const progress = state.progress ? progressText(state.progress) : null
  if (progress) items.push({ id: 'data-progress', tone: 'neutral', title: progress })
  if (state.refresh === 'cadence')
    items.push({ id: 'data-refresh', tone: 'neutral', title: cadence(state.cadenceUntil) })
  else if (state.refresh === 'not_started')
    items.push({
      id: 'data-refresh',
      tone: 'warn',
      title: 'The refresh did not start.',
      detail: 'Reload the document and try again.',
      action: { label: 'Reload', onClick: on.onReload },
    })
  else if (state.refresh === 'failed')
    items.push({ id: 'data-refresh', tone: 'warn', title: 'The refresh failed.' })
  else if (state.refresh === 'confirming' || state.refresh === 'waiting')
    items.push({
      id: 'data-refresh',
      tone: 'neutral',
      title: 'Refreshing data…',
      detail: 'Waiting for confirmation.',
    })
  else if (state.refresh === 'unconfirmed')
    items.push({
      id: 'data-refresh',
      tone: 'neutral',
      title: 'The refresh isn’t confirmed yet.',
      detail: 'The numbers update when it finishes.',
    })
  return items
}

export function Notes({ items }: { items: NoteItem[] }) {
  if (items.length === 0) return null
  if (items.length === 1) {
    const only = items[0]!
    const actions = [only.action, only.secondary].filter((a): a is NoteAction => !!a)
    return (
      <Note
        tone={only.tone}
        role="status"
        heading={typeof only.title === 'string' ? only.title : undefined}
        actions={actions}
      >
        {only.detail ?? ''}
      </Note>
    )
  }
  return <Note items={byUrgency(items)} role="status" />
}
