import { useQuery, useQueryClient } from '@tanstack/react-query'
import { createContext, useContext, type ReactNode } from 'react'
import type { ApiClient } from '../../../api/client'
import {
  ConnectionCard,
  type ConnectionCardProps,
  type ConnectionKey,
} from '../../../patterns/ConnectionCard'
import {
  CONNECTION_TESTS_QUERY_KEY,
  type ConnectionTests,
  type ServerConfigApi,
  type SettingsResponse,
} from '../api'
import { StateView } from '../../../patterns/StateView'

export interface ConnectionContext {
  data: SettingsResponse
  client: ServerConfigApi
  api: ApiClient
}

export interface ConnectionModule {
  area: string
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
    <StateView state="loading" message={`Loading ${what}…`} />
  )
}

const MINUTE = 60_000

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
    client.recordConnectionTest(connection, result.ok, result.text, config).then(
      () => queryClient.invalidateQueries({ queryKey: CONNECTION_TESTS_QUERY_KEY }),
      () => undefined,
    )
  }
  if (tests.isPending) return <Loading failed={false} what="connections" />
  return (
    <TestsContext.Provider value={{ results: tests.data?.results ?? {}, record }}>
      {children}
    </TestsContext.Provider>
  )
}

export function fingerprint(...parts: unknown[]): string {
  let h = 5381
  for (const ch of JSON.stringify(parts)) h = ((h * 33) ^ ch.charCodeAt(0)) >>> 0
  return h.toString(36)
}

export function TrackedConnectionCard({
  ready,
  config,
  ...props
}: ConnectionCardProps & { ready: boolean; config?: string }) {
  const { results, record } = useContext(TestsContext)
  const queryClient = useQueryClient()
  const keys = props.keyFields ?? (props.keyField ? [props.keyField] : [])
  const recheck =
    <A extends unknown[]>(fn: (...args: A) => Promise<string>) =>
    async (...args: A) => {
      const text = await fn(...args)
      void queryClient.invalidateQueries({ queryKey: CONNECTION_TESTS_QUERY_KEY })
      return text
    }
  const tracked = (key: ConnectionKey): ConnectionKey => ({
    ...key,
    onSave: recheck(key.onSave),
    onRemove: key.onRemove && recheck(key.onRemove),
  })
  const settings =
    config ??
    fingerprint(
      (props.fields ?? []).map((f) => f.value),
      keys.map((k) => k.stored),
    )
  const recorded = ready ? results[props.id] : undefined
  const calm = props.status.tone === 'off' || props.status.tone === 'ok'
  const current = recorded && !recorded.stale && recorded.fingerprint === settings
  const last = current && calm ? recorded : undefined
  const staleFailure = !last && recorded && calm && !recorded.ok ? recorded : undefined
  const checked = (r: { at: string; by?: string | null }) =>
    `checked ${timeAgo(r.at)}${r.by ? ` by ${r.by}` : ''}`
  return (
    <ConnectionCard
      {...props}
      keyField={props.keyField && tracked(props.keyField)}
      keyFields={props.keyFields?.map(tracked)}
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
