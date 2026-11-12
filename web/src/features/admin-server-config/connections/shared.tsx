import { Button } from '@keboola/design'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { createContext, useContext, type ReactNode } from 'react'
import type { ApiClient } from '../../../api/client'
import {
  ConnectionCard,
  type ConnectionCardProps,
  type ConnectionKey,
} from '../../../patterns/ConnectionCard'
import { formatTimestamp } from '../../../patterns'
import { READ_ONLY_REASON } from '../access'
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

export interface CardOverrides {
  title?: string
  about?: string
  facts?: { label: string; value: ReactNode }[]
  actions?: ReactNode
  footer?: ReactNode
}

export const valueOf = (data: SettingsResponse, key: string): unknown =>
  data.settings.find((s) => s.key === key)?.value ?? null

export const text = (v: unknown) => (typeof v === 'string' ? v.trim() : '')

export function Loading({
  failed,
  what,
  onRetry,
}: {
  failed: boolean
  what: string
  onRetry: () => void
}) {
  if (!failed) return <StateView state="loading" message={`Loading ${what}…`} />
  return (
    <StateView
      state="failed"
      message={`Couldn't load ${what}.`}
      action={
        <Button type="button" variant="secondary" size="small" onClick={onRetry}>
          Try again
        </Button>
      }
    />
  )
}

const EditContext = createContext(true)

export const EditProvider = EditContext.Provider

export function WriteControls({ children }: { children: ReactNode }) {
  const canEdit = useContext(EditContext)
  if (canEdit) return <>{children}</>
  return (
    <>
      <p className="settings__hint">{READ_ONLY_REASON}</p>
      <fieldset disabled style={{ border: 0, margin: 0, padding: 0, minInlineSize: 0 }}>
        {children}
      </fieldset>
    </>
  )
}

function readOnlyView(
  props: ConnectionCardProps,
  adminKeys: boolean,
): Pick<ConnectionCardProps, 'facts' | 'fields' | 'keyField' | 'keyFields'> {
  const lock = (key: ConnectionKey): ConnectionKey =>
    adminKeys ? key : { ...key, lockedReason: key.lockedReason ?? READ_ONLY_REASON }
  return {
    facts: [
      ...(props.facts ?? []),
      ...(props.fields ?? []).map((f) => ({ label: f.label, value: f.value || 'Not set' })),
    ],
    fields: undefined,
    keyField: props.keyField && lock(props.keyField),
    keyFields: props.keyFields?.map(lock),
  }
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
  if (tests.isPending)
    return <Loading failed={false} what="connections" onRetry={() => void tests.refetch()} />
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
  adminKeys = false,
  ...given
}: Omit<ConnectionCardProps, 'outdated'> & {
  ready: boolean
  config?: string
  adminKeys?: boolean
}) {
  const canEdit = useContext(EditContext)
  const props = canEdit ? given : { ...given, ...readOnlyView(given, adminKeys) }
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
      (given.fields ?? []).map((f) => f.value),
      keys.map((k) => k.stored),
    )
  const recorded = ready ? results[props.id] : undefined
  const calm = props.status.tone === 'off' || props.status.tone === 'ok'
  const current = recorded && !recorded.stale && recorded.fingerprint === settings
  const last = current && calm ? recorded : undefined
  const staleFailure = !last && recorded && calm && !recorded.ok ? recorded : undefined
  const checked = (r: { at: string; by?: string | null }) =>
    `checked ${formatTimestamp(r.at)}${r.by ? ` by ${r.by}` : ''}`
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
      outdated={!current}
      onTested={(result) => {
        record(props.id, result, settings)
        props.onTested?.(result)
      }}
    />
  )
}
