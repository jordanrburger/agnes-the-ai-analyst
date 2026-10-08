// File storage, monitoring (trace export) and artifact usage reporting.
// Three cards: where artifact files are kept, where traces are sent, and where usage records go.

import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import type { ApiClient } from '../../../api/client'
import { ApiError, unwrap } from '../../../api/errors'
import type { ConnectionKey, ConnectionTone } from '../../../patterns/ConnectionCard'
import { AppLink, settingAnchor } from '../../../patterns/settingsParts'
import { Loading, timeAgo, TrackedConnectionCard, type ConnectionModule } from './shared'

const STORE_KEY = ['server-config', 'storage', 'store-credentials'] as const
const STORE_HEALTH_KEY = ['server-config', 'storage', 'store-health'] as const
const OTLP_KEY = ['server-config', 'monitoring', 'otlp-status'] as const
const USAGE_KEY = ['server-config', 'monitoring', 'usage-telemetry'] as const

const POSTGRES_ONLY = 'Needs the full server setup (a Postgres database). Ask whoever runs Agnes.'

/** A link straight to one setting on this page's area. */
const settingLink = (area: string, key: string, text: string) => (
  <AppLink href={`/admin/server-config-next/${area}#${settingAnchor(key)}`}>{text}</AppLink>
)
const NO_VAULT =
  "This server can't store secrets yet. Ask whoever runs it to set AGNES_VAULT_KEY, then try again."
const HOURLY_LIMIT = 'Too many tests this hour. Try again later.'
const BAD_HEADERS = 'Those headers are not a valid list of name=value pairs with safe values.'

/** Postgres-only endpoints answer with an error naming the Postgres requirement on DuckDB. */
const needsPostgres = (err: unknown) =>
  err instanceof Error && /requires[_ ](the )?postgres/i.test(err.message)

/** A refusal because the server has no vault key to encrypt secrets with, in plain words. */
function vaultAware(err: unknown): Error {
  if (err instanceof ApiError && err.status === 409 && /vault_key/i.test(err.message))
    return new Error(NO_VAULT, { cause: err })
  return err instanceof Error ? err : new Error(String(err))
}

/** A refused header list, in plain words. */
function headersAware(err: unknown): Error {
  if (err instanceof ApiError && err.status === 422) return new Error(BAD_HEADERS, { cause: err })
  return vaultAware(err)
}

const when = (iso: string | null | undefined) =>
  iso && !Number.isNaN(new Date(iso).getTime()) ? timeAgo(iso) : undefined

const lines = (notes: (ReactNode | false | null | undefined)[]) => {
  const shown = notes.filter(Boolean) as ReactNode[]
  return shown.length ? shown.map((n, i) => <p key={i}>{n}</p>) : undefined
}

function validHeaderList(value: string): string | undefined {
  return value.includes('=')
    ? undefined
    : 'That is not a header list. Write name=value pairs separated by commas.'
}

// ---------------------------------------------------------------------------
// File storage

const STORE_ERRORS: Record<string, string> = {
  auth: 'The store refused the keys. Check that they are right and allowed to write to the bucket.',
  not_found: "The bucket or folder doesn't exist. Check the bucket name.",
  timeout: "The store didn't answer in time. Check that its address is right and the store is up.",
  unreachable: "Agnes can't reach the store. Check the store address.",
  misconfigured: "The store's settings are incomplete or invalid. Check the address and bucket.",
  unknown: 'The store check failed.',
}

const storeError = (error: string | null | undefined) =>
  STORE_ERRORS[error ?? 'unknown'] ?? 'The store check failed.'

function storeSignIn(source: string): string {
  if (source === 'none') return 'Not needed (files stay on the server disk)'
  if (source.startsWith('adc')) {
    const account = source.slice(3).replace(/^:/, '')
    return `The server's own Google identity${account ? ` (${account})` : ''}`
  }
  const labels: Record<string, string> = {
    vault: 'Keys saved here',
    legacy_env: "Keys from the server's environment",
    default_chain: "The server's own sign-in (no keys saved here)",
    invalid: 'Only one of the two keys is saved',
    not_configured: 'Store not set up',
  }
  return labels[source] ?? source
}

function StoreConnection({ api }: { api: ApiClient }) {
  const queryClient = useQueryClient()
  // The server takes the two keys together and never shows them back, so a key typed in one
  // row waits here until the other is added. Only the card's own memory ever holds it.
  const half = useRef<{ access_key?: string; secret_key?: string }>({})
  const [waitingFor, setWaitingFor] = useState<string | null>(null)
  // A half-typed pair never outlives the card.
  useEffect(
    () => () => {
      half.current = {}
    },
    [],
  )
  const creds = useQuery({
    queryKey: STORE_KEY,
    queryFn: () => unwrap(api.GET('/api/admin/artifacts/store-credentials')),
  })
  const health = useQuery({
    queryKey: STORE_HEALTH_KEY,
    queryFn: () => unwrap(api.GET('/api/admin/artifacts/usage')),
  })
  const id = 'card-artifacts-store-credentials-section'
  const title = 'File storage'
  const about = 'Where Agnes keeps the files people publish as artifacts.'
  if (health.isError && needsPostgres(health.error))
    return (
      <TrackedConnectionCard
        id={id}
        ready={false}
        title={title}
        about={about}
        status={{ tone: 'off', text: 'Not available on this server' }}
        defaultOpen
        note={<p>{POSTGRES_ONLY}</p>}
      />
    )
  const c = creds.data
  if (!c) return <Loading failed={creds.isError} what="file storage" />
  const store = health.data?.store ?? null
  const source = c.source
  const configured = source !== 'not_configured'
  const keyless =
    configured &&
    (source === 'none' ||
      source.startsWith('adc') ||
      store?.backend === 'gcs' ||
      store?.backend === 'local')
  const incomplete = source === 'invalid'
  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: STORE_KEY })
    void queryClient.invalidateQueries({ queryKey: STORE_HEALTH_KEY })
  }

  const storeKeyRows = (): ConnectionKey[] => {
    const rowFor = (
      field: 'access_key' | 'secret_key',
      label: string,
      other: string,
      stored: boolean,
    ): ConnectionKey => ({
      label,
      stored,
      statusText: half.current[field] ? 'Waiting for the other key' : undefined,
      hint: `${half.current[field] ? 'Waiting for the other key, not saved yet. ' : ''}Agnes saves the ${label.toLowerCase()} and the ${other.toLowerCase()} together, so add both. Once both are in, they apply right away, no restart.`,
      onSave: async (value) => {
        half.current[field] = value
        const { access_key, secret_key } = half.current
        if (!access_key || !secret_key) {
          setWaitingFor(other.toLowerCase())
          return `Noted. Now add the ${other.toLowerCase()} to save them.`
        }
        try {
          await unwrap(
            api.PUT('/api/admin/artifacts/store-credentials', { body: { access_key, secret_key } }),
          )
        } catch (err) {
          throw vaultAware(err)
        } finally {
          half.current = {}
          setWaitingFor(null)
          refresh()
        }
        return 'Saved. Testing it now…'
      },
      onRemove: async () => {
        try {
          await unwrap(api.DELETE('/api/admin/artifacts/store-credentials'))
        } finally {
          half.current = {}
          setWaitingFor(null)
          refresh()
        }
        return 'Both keys removed.'
      },
      removeNote:
        "Both saved keys are removed, not just this one. The store then falls back to keys from the server's environment, or to the server's own sign-in.",
    })
    return [
      rowFor('access_key', 'Access key ID', 'Secret key', c.access_key_set),
      rowFor('secret_key', 'Secret key', 'Access key ID', c.secret_key_set),
    ]
  }

  let status: { tone: ConnectionTone; text: string }
  if (!configured) status = { tone: 'warn', text: 'Not set up' }
  else if (incomplete) status = { tone: 'bad', text: 'Keys incomplete' }
  else if (store && !store.ok) status = { tone: 'bad', text: "Store isn't answering" }
  else status = { tone: 'off', text: store?.ok ? 'Reachable, writing not tested' : 'Not tested' }

  const checked = when(store?.checked_at)
  const facts = [
    { label: 'Signs in with', value: storeSignIn(source) },
    store?.bucket ? { label: 'Bucket', value: store.bucket } : null,
    store?.backend === 's3'
      ? { label: 'Address', value: store.endpoint || 'Amazon S3 (standard address)' }
      : null,
    checked ? { label: 'Last health check', value: checked } : null,
  ].filter(Boolean) as { label: string; value: string }[]

  return (
    <TrackedConnectionCard
      id={id}
      ready={configured && !incomplete}
      title={title}
      about={about}
      status={status}
      note={lines([
        !configured && (
          <>
            The store isn't set up yet. Start with{' '}
            {settingLink('server', 'artifacts.object_store.endpoint_url', 'the store endpoint')}, or
            ask whoever runs the server.
          </>
        ),
        incomplete &&
          'Only one of the two keys is saved. Paste both again, or remove the saved key and start over.',
        keyless && 'This kind of store needs no access keys.',
        source === 'legacy_env' &&
          "The keys currently come from the server's environment. Keys saved here take over as soon as you add them.",
        store && !store.ok && storeError(store.error),
      ])}
      facts={facts}
      keyFields={keyless ? undefined : storeKeyRows()}
      test={{
        label: 'Test write access',
        blockedReason: !configured
          ? 'Set up the store first.'
          : waitingFor
            ? `Add the ${waitingFor} to finish saving the keys.`
            : incomplete
              ? 'Save both keys again first.'
              : undefined,
        run: async () => {
          try {
            const result = await unwrap(api.POST('/api/admin/artifacts/store-probe'))
            return result.ok
              ? { ok: true, text: 'The store accepted a test write, a read and a delete.' }
              : { ok: false, text: storeError(result.error) }
          } finally {
            refresh()
          }
        },
      }}
    />
  )
}

// ---------------------------------------------------------------------------
// Trace export

const CONTENT_MODES: Record<string, string> = {
  off: 'Sizes and timings only, no prompts or answers',
  pseudonymized: 'Prompts and answers, with identifying details replaced',
  full: 'Full prompts and answers',
}

function OtlpConnection({ api }: { api: ApiClient }) {
  const queryClient = useQueryClient()
  const q = useQuery({
    queryKey: OTLP_KEY,
    queryFn: () => unwrap(api.GET('/api/admin/observability/otlp-status')),
  })
  const s = q.data
  if (!s) return <Loading failed={q.isError} what="trace export" />
  const refresh = () => void queryClient.invalidateQueries({ queryKey: OTLP_KEY })
  const hasCollector = s.source === 'instance'
  const unreadable = s.headers_set && !s.headers_valid
  let status: { tone: ConnectionTone; text: string }
  if (s.endpoint_refused) status = { tone: 'bad', text: 'Collector address refused' }
  else if (unreadable) status = { tone: 'bad', text: 'Saved headers unreadable' }
  else if (!hasCollector) status = { tone: 'off', text: 'Off' }
  else status = { tone: 'off', text: s.headers_set ? 'Headers saved, not tested' : 'Not tested' }

  const policy = s.content_export
  const facts = [
    { label: 'Collector', value: s.endpoint_host ?? 'None set' },
    { label: 'Auth headers', value: s.headers_set ? 'Saved' : 'None' },
    {
      label: 'What traces contain',
      value:
        (CONTENT_MODES[policy.mode] ?? policy.mode) +
        (policy.mode !== policy.requested_mode
          ? ` (the settings ask for "${policy.requested_mode}", which is not fully approved)`
          : ''),
    },
    policy.approved_by
      ? {
          label: 'Approved by',
          value: `${policy.approved_by}${policy.approved_at ? `, ${policy.approved_at}` : ''}`,
        }
      : null,
  ].filter(Boolean) as { label: string; value: string }[]

  return (
    <TrackedConnectionCard
      id="card-otlp-export-section"
      ready={hasCollector && s.headers_valid}
      title="Monitoring (trace export)"
      about="Agnes can send traces of AI calls and agent turns to a monitoring collector. What they may contain is a recorded decision that only whoever runs the server can change."
      status={status}
      note={lines([
        !hasCollector && !s.endpoint_refused && (
          <>
            No collector is set, so traces aren't sent anywhere.{' '}
            {settingLink('server', 'observability.otlp.endpoint', 'Add its address')}.
          </>
        ),
        s.endpoint_refused &&
          "The collector address is turned down: Agnes won't send to private or invalid addresses unless whoever runs the server allows it.",
        unreadable && "The saved headers can't be read or aren't safe to send. Paste them again.",
        s.endpoint_pinned &&
          'The collector address is fixed by whoever runs the server, so it can’t be changed here.',
        ...policy.warnings,
      ])}
      facts={facts}
      keyField={{
        label: 'Collector auth headers',
        stored: s.headers_set,
        placeholder: s.headers_set
          ? 'Paste new headers to replace them'
          : 'Authorization=Bearer%20abc',
        hint: 'Written as name=value pairs separated by commas, with spaces in values written as %20. Leave it out if the collector needs none.',
        validate: validHeaderList,
        onSave: async (value) => {
          try {
            await unwrap(api.PUT('/api/admin/observability/otlp-headers', { body: { value } }))
          } catch (err) {
            throw headersAware(err)
          } finally {
            refresh()
          }
          return 'Saved. Testing it now…'
        },
        onRemove: async () => {
          try {
            await unwrap(api.DELETE('/api/admin/observability/otlp-headers'))
          } finally {
            refresh()
          }
          return 'Headers removed.'
        },
        removeNote:
          'Traces are then sent without auth headers, which a collector that needs them will refuse.',
      }}
      test={{
        label: 'Send test span',
        blockedReason: hasCollector ? undefined : 'Set the collector address first.',
        run: async () => {
          try {
            const r = await unwrap(api.POST('/api/admin/observability/otlp-test'))
            return r.ok
              ? {
                  ok: true,
                  text: `${r.endpoint_host ?? 'The collector'} accepted it (${r.duration_ms} ms).`,
                }
              : { ok: false, text: r.error ?? 'The collector did not accept it.' }
          } catch (err) {
            if (err instanceof ApiError && err.status === 429)
              return { ok: false, text: HOURLY_LIMIT }
            throw err
          }
        },
      }}
    />
  )
}

// ---------------------------------------------------------------------------
// Usage reporting

function UsageConnection({ api }: { api: ApiClient }) {
  const queryClient = useQueryClient()
  const q = useQuery({
    queryKey: USAGE_KEY,
    queryFn: async () => {
      const [status, headers] = await Promise.all([
        unwrap(api.GET('/api/admin/artifacts/usage-telemetry/status')),
        unwrap(api.GET('/api/admin/artifacts/usage-telemetry/headers')),
      ])
      return { status, headers }
    },
  })
  const id = 'card-artifacts-usage-telemetry-section'
  const title = 'Usage reporting'
  const about = 'Agnes can send records of how artifacts are used to a collector you run.'
  if (q.isError && needsPostgres(q.error))
    return (
      <TrackedConnectionCard
        id={id}
        ready={false}
        title={title}
        about={about}
        status={{ tone: 'off', text: 'Not available on this server' }}
        defaultOpen
        note={<p>{POSTGRES_ONLY}</p>}
      />
    )
  if (!q.data) return <Loading failed={q.isError} what="usage reporting" />
  const { status: s, headers } = q.data
  const refresh = () => void queryClient.invalidateQueries({ queryKey: USAGE_KEY })
  const hasCollector = !!s.endpoint_host

  let status: { tone: ConnectionTone; text: string }
  if (s.enabled && !hasCollector) status = { tone: 'bad', text: 'Collector address missing' }
  else if (s.paused) status = { tone: 'bad', text: 'Delivery paused' }
  else if (s.enabled && s.last_error) status = { tone: 'bad', text: 'Delivery failing' }
  else if (!s.enabled) status = { tone: 'off', text: 'Off' }
  else if (s.last_success_at) status = { tone: 'ok', text: 'Delivering records' }
  else
    status = { tone: 'off', text: headers.has_value ? 'Headers saved, not tested' : 'Not tested' }

  const oldest = when(s.oldest_pending_at)
  const facts = [
    { label: 'Collector', value: s.endpoint_host ?? 'None set' },
    { label: 'Auth headers', value: s.headers_set ? 'Saved' : 'None' },
    { label: 'Waiting to be sent', value: String(s.backlog) },
    oldest ? { label: 'Oldest waiting', value: oldest } : null,
    { label: 'Last delivered', value: when(s.last_success_at) ?? 'Never' },
  ].filter(Boolean) as { label: string; value: string }[]

  return (
    <TrackedConnectionCard
      id={id}
      ready={hasCollector}
      title={title}
      about={about}
      status={status}
      note={lines([
        !s.enabled && (
          <>
            Usage reporting is switched off.{' '}
            {settingLink('integrations', 'artifacts.usage_telemetry.enabled', 'Turn it on')}.
          </>
        ),
        s.enabled && !hasCollector && (
          <>
            Reporting is on but no collector address is set.{' '}
            {settingLink('integrations', 'artifacts.usage_telemetry.endpoint', 'Add it')}.
          </>
        ),
        s.paused && 'Delivery stopped after repeated failures. A passing test resumes it.',
        s.last_error && `Last problem: ${s.last_error}`,
        s.rejected_records > 0 &&
          `The collector turned down ${s.rejected_records} record${s.rejected_records === 1 ? '' : 's'}.`,
      ])}
      facts={facts}
      keyField={{
        label: 'Collector auth headers',
        stored: headers.has_value,
        placeholder: headers.has_value
          ? 'Paste new headers to replace them'
          : 'Authorization=Bearer abc,X-Team=data',
        hint: 'Written as name=value pairs separated by commas. Leave it out if the collector needs none.',
        validate: validHeaderList,
        onSave: async (value) => {
          try {
            await unwrap(
              api.PUT('/api/admin/artifacts/usage-telemetry/headers', { body: { value } }),
            )
          } catch (err) {
            throw headersAware(err)
          } finally {
            refresh()
          }
          return 'Saved. Testing it now…'
        },
        onRemove: async () => {
          try {
            await unwrap(api.DELETE('/api/admin/artifacts/usage-telemetry/headers'))
          } finally {
            refresh()
          }
          return 'Headers removed.'
        },
        removeNote:
          'Records are then sent without auth headers, which a collector that needs them will refuse.',
      }}
      test={{
        label: 'Send test record',
        blockedReason: hasCollector ? undefined : 'Set the collector address first.',
        run: async () => {
          try {
            const r = await unwrap(api.POST('/api/admin/artifacts/usage-telemetry/test'))
            return r.ok
              ? {
                  ok: true,
                  text: `The collector accepted it${r.status_code ? ` (HTTP ${r.status_code}, ${r.duration_ms} ms)` : ''}.`,
                }
              : { ok: false, text: r.error ?? 'The collector did not accept it.' }
          } catch (err) {
            if (err instanceof ApiError && err.status === 429)
              return { ok: false, text: HOURLY_LIMIT }
            throw err
          } finally {
            refresh()
          }
        },
      }}
    />
  )
}

export const storageMonitoringModules: ConnectionModule[] = [
  {
    area: 'server',
    replaces: ['artifacts-store-credentials-section', 'otlp-export-section'],
    render: ({ api }) => (
      <>
        <StoreConnection api={api} />
        <OtlpConnection api={api} />
      </>
    ),
  },
  {
    area: 'integrations',
    replaces: ['artifacts-usage-telemetry-section'],
    render: ({ api }) => <UsageConnection api={api} />,
  },
]
