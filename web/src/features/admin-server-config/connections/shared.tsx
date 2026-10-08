// Shared by every connection module: the module contract, loading/failed lines, and a
// connection card that remembers its last test across reloads and admins.

import { useQuery, useQueryClient } from '@tanstack/react-query'
import { createContext, useContext, type ReactNode } from 'react'
import type { ApiClient } from '../../../api/client'
import { ConnectionCard, type ConnectionCardProps } from '../../../patterns/ConnectionCard'
import {
  CONNECTION_TESTS_QUERY_KEY,
  type ConnectionTests,
  type ServerConfigApi,
  type SettingsResponse,
} from '../api'

export interface ConnectionContext {
  data: SettingsResponse
  client: ServerConfigApi
  /** The raw API client, for endpoints only one connection uses. */
  api: ApiClient
}

/** One rebuilt connection (or a few that belong together) in one area. */
export interface ConnectionModule {
  area: string
  /** Classic-page card ids this replaces, so their "Open classic settings" links go away. */
  replaces: string[]
  render: (ctx: ConnectionContext) => ReactNode
}

export const valueOf = (data: SettingsResponse, key: string): unknown =>
  data.settings.find((s) => s.key === key)?.value ?? null

export const text = (v: unknown) => (typeof v === 'string' ? v.trim() : '')

export function Loading({ failed, what }: { failed: boolean; what: string }) {
  return failed ? (
    <p className="settings__error" role="alert">
      Couldn't load {what}. Reload the page to try again.
    </p>
  ) : (
    <p className="settings__hint">Loading {what}…</p>
  )
}

const MINUTE = 60_000

/** "just now", "5 minutes ago", "2 days ago". */
export function timeAgo(iso: string, now = Date.now()): string {
  const ms = now - new Date(iso).getTime()
  if (!Number.isFinite(ms) || ms < MINUTE) return 'just now'
  const units: [number, string][] = [
    [365 * 24 * 60, 'year'],
    [30 * 24 * 60, 'month'],
    [24 * 60, 'day'],
    [60, 'hour'],
    [1, 'minute'],
  ]
  const minutes = Math.floor(ms / MINUTE)
  for (const [size, unit] of units) {
    const n = Math.floor(minutes / size)
    if (n >= 1) return `${n} ${unit}${n === 1 ? '' : 's'} ago`
  }
  return 'just now'
}

interface Tests {
  results: ConnectionTests['results']
  record: (connection: string, result: { ok: boolean; text: string }, config: string) => void
}

const TestsContext = createContext<Tests>({ results: {}, record: () => undefined })

/** Loads the last recorded test of every connection and records new ones. */
export function ConnectionTestsProvider({
  client,
  children,
}: {
  client: ServerConfigApi
  children: ReactNode
}) {
  const queryClient = useQueryClient()
  const tests = useQuery({ queryKey: CONNECTION_TESTS_QUERY_KEY, queryFn: client.connectionTests })
  const record: Tests['record'] = (connection, result, config) => {
    // Best effort: a failed record must never hide the result the admin just saw.
    client.recordConnectionTest(connection, result.ok, result.text, config).then(
      () => queryClient.invalidateQueries({ queryKey: CONNECTION_TESTS_QUERY_KEY }),
      () => undefined,
    )
  }
  // Cards decide open/compact from their status when they first appear, so wait for it.
  if (tests.isPending) return <Loading failed={false} what="connections" />
  return (
    <TestsContext.Provider value={{ results: tests.data?.results ?? {}, record }}>
      {children}
    </TestsContext.Provider>
  )
}

/** A short, stable hash of the non-secret settings a test ran against (never a key). */
export function fingerprint(...parts: unknown[]): string {
  let h = 5381
  for (const ch of JSON.stringify(parts)) h = ((h * 33) ^ ch.charCodeAt(0)) >>> 0
  return h.toString(36)
}

/**
 * A ConnectionCard that shows the last recorded test ("Working · checked 2 days ago by Dana")
 * once the connection has what a test needs (`ready`), and records every test it runs.
 * A live problem (warn or bad status) always wins over an old result, and a result recorded
 * against other settings (a different `config` fingerprint) no longer counts.
 */
export function TrackedConnectionCard({
  ready,
  config,
  ...props
}: ConnectionCardProps & { ready: boolean; config?: string }) {
  const { results, record } = useContext(TestsContext)
  // Unless the module says otherwise, a result belongs to the card's own settings and to which
  // keys were saved when it ran: change an address or remove a key and it no longer counts.
  const keys = props.keyFields ?? (props.keyField ? [props.keyField] : [])
  const settings =
    config ??
    fingerprint(
      (props.fields ?? []).map((f) => f.value),
      keys.map((k) => k.stored),
    )
  const recorded = ready ? results[props.id] : undefined
  const calm = props.status.tone === 'off' || props.status.tone === 'ok'
  const last = recorded && calm && recorded.fingerprint === settings ? recorded : undefined
  // A failure from before the settings changed still stands until a new test says otherwise;
  // the overview lists it too, so the card must not look untested.
  const staleFailure = !last && recorded && calm && !recorded.ok ? recorded : undefined
  const checked = (r: { at: string; by?: string | null }) =>
    `checked ${timeAgo(r.at)}${r.by ? ` by ${r.by}` : ''}`
  return (
    <ConnectionCard
      {...props}
      status={
        last
          ? { tone: last.ok ? 'ok' : 'bad', text: last.ok ? 'Working' : 'Test failed' }
          : staleFailure
            ? { tone: 'warn', text: 'Last test failed, settings changed since' }
            : props.status
      }
      statusNote={
        last
          ? checked(last)
          : staleFailure
            ? `${checked(staleFailure)}. Test again to check.`
            : props.statusNote
      }
      onTested={(result) => {
        record(props.id, result, settings)
        props.onTested?.(result)
      }}
    />
  )
}
