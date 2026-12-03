import { Button, Select, Switch, TextInput } from '@keboola/design'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import type { ApiClient } from '../../../api/client'
import { ApiError, unwrap } from '../../../api/errors'
import type { components } from '../../../api/schema'
import { useBrand } from '../../../brand'
import { ConfirmAction } from '../../../patterns/ConfirmAction'
import { ConnectionCard, type ConnectionTone } from '../../../patterns/ConnectionCard'
import { formatTimestamp } from '../../../patterns'
import { toast } from '../../../patterns/toast'
import { modelOption } from '../copy'
import { messageOf, OVERVIEW_QUERY_KEY, type ServerConfigApi, type SettingsResponse } from '../api'
import {
  Loading,
  text,
  fingerprint,
  TrackedConnectionCard,
  valueOf,
  WriteControls,
  type ConnectionModule,
} from './shared'

type Schemas = components['schemas']
type RestartList = Schemas['RestartList']
type RestartRequest = Schemas['RestartRequestOut']
type ModelsResponse = Schemas['CodeReviewModelsResponse']
type SummariesResponse = Schemas['SummariesSettingsResponse']

const postgresOnly = (brandName: string): string =>
  `Needs the full server setup (a Postgres database). Ask whoever runs ${brandName}.`

function plainError(err: unknown): Error {
  if (err instanceof ApiError) return new Error(messageOf(err.detail, err.message), { cause: err })
  return err instanceof Error ? err : new Error(String(err))
}

const PROCESS_QUERY_KEY = ['server-config', 'processes'] as const

const PROCESS_NAMES: Record<string, { name: string; what: string }> = {
  api: { name: 'Web server', what: 'Serves this page and the API.' },
  worker: { name: 'Background worker', what: 'Runs syncs, summaries and other background jobs.' },
  scheduler: { name: 'Scheduler', what: 'Starts jobs on their schedules.' },
  gateway: { name: 'Live updates', what: 'Pushes live notifications to open pages.' },
}

const LANE_NAMES: Record<string, string> = {
  heavy: 'Heavy jobs',
  light: 'Quick jobs',
  extraction: 'Data extraction',
  agent: 'Agent jobs',
}

const ALL_LANES = '__all__'

const nameOf = (target: string) => PROCESS_NAMES[target]?.name ?? target

type ProcessData = { unavailable: true } | { unavailable: false; list: RestartList }

async function loadProcesses(api: ApiClient): Promise<ProcessData> {
  try {
    const list = await unwrap(
      api.GET('/api/admin/processes/restarts', { params: { query: { limit: 20 } } }),
    )
    return { unavailable: false, list }
  } catch (err) {
    if (err instanceof ApiError && err.status === 501) return { unavailable: true }
    throw err
  }
}

const RESTART_TURN_MS = 5 * 60 * 1000

const RESTART_WATCH_MS = 30 * 60 * 1000

function recentRestart(request: RestartRequest | undefined): boolean {
  if (!request) return false
  const recent = (at: string | null | undefined) =>
    at != null && Date.now() - Date.parse(at) < RESTART_WATCH_MS
  return recent(request.requested_at) || request.acks.some((a) => recent(a.acknowledged_at))
}

function restartInProgress(request: RestartRequest | undefined): boolean {
  if (!request || request.target === 'scheduler') return false
  const back = new Set(
    request.acks.filter((a) => a.outcome === 'returned').map((a) => a.process_id),
  )
  return request.acks.some(
    (a) =>
      a.outcome === 'restarting' &&
      !back.has(a.process_id) &&
      a.acknowledged_at != null &&
      Date.now() - Date.parse(a.acknowledged_at) < RESTART_TURN_MS,
  )
}

function lastRestart(request: RestartRequest | undefined): string {
  if (!request) return 'No restart requested yet.'
  const when = request.requested_at ? formatTimestamp(request.requested_at) : 'earlier'
  const lane = request.lane ? ` (${LANE_NAMES[request.lane] ?? request.lane})` : ''
  if (!request.acks.length)
    return recentRestart(request)
      ? `Restart requested ${when}${lane}. Waiting for it to answer.`
      : `Restart requested ${when}${lane}. No process answered it.`
  const restarted = request.acks.filter((a) => a.outcome === 'restarting').length
  if (!restarted)
    return `Restart requested ${when}${lane}, but it could not restart itself because nothing is set up to start it again.`
  const back = request.acks.filter((a) => a.outcome === 'returned').length
  if (restartInProgress(request))
    return `Restart requested ${when}${lane}. Restarting one at a time: ${back} of ${restarted} that started restarting reported back.`
  return request.target === 'scheduler'
    ? `Restart requested ${when}${lane}. The scheduler acknowledged it.`
    : `Restart requested ${when}${lane}: ${restarted} started restarting, ${back} reported back.`
}

function confirmText(target: string, lane: string, serving: RestartList['this_process']): string {
  const who =
    target === 'scheduler'
      ? 'The scheduler'
      : `Every ${nameOf(target).toLowerCase()}${lane ? ` running ${(LANE_NAMES[lane] ?? lane).toLowerCase()}` : ''}`
  const parts = [`${who} shuts down cleanly and starts again, usually within a minute.`]
  if (target !== 'scheduler')
    parts.push(
      'Several of them restart one at a time, each once the previous one is ready again (or after five minutes if it is not), so the rest keep serving.',
    )
  if (target === 'scheduler')
    parts.push(
      'While it is down no scheduled job starts. It waits a minute after coming back, then picks up every schedule as saved.',
    )
  if (target === 'worker')
    parts.push(
      'Running jobs get up to 45 seconds to finish. A job still running after that is picked up again later, so cancel a stuck job first.',
    )
  const sameProcess =
    target !== 'scheduler' &&
    serving.roles.includes(target) &&
    (!lane || (target === 'worker' && serving.lanes.includes(lane)))
  if (sameProcess)
    parts.push(
      serving.all_in_one
        ? 'This server runs that in the same process as this page, so the page is unavailable until it is back.'
        : 'The process behind this page restarts too, in its turn; if the page stops answering, reload it.',
    )
  return parts.join(' ')
}

function ProcessList({
  list,
  api,
  restartPending,
}: {
  list: RestartList
  api: ApiClient
  restartPending: boolean
}) {
  const brand = useBrand()
  const queryClient = useQueryClient()
  const [lane, setLane] = useState(ALL_LANES)
  const [asking, setAsking] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null)
  const serving = list.this_process
  const canRestart = serving.supervised

  useEffect(() => {
    if (!message?.ok) return
    const timer = setTimeout(
      () => void queryClient.invalidateQueries({ queryKey: PROCESS_QUERY_KEY }),
      15_000,
    )
    return () => clearTimeout(timer)
  }, [message, queryClient])

  const restart = async (target: string) => {
    const chosen = target === 'worker' && lane !== ALL_LANES ? lane : null
    setBusy(true)
    try {
      const created = await unwrap(
        api.POST('/api/admin/processes/restart', {
          body: {
            target: target as 'api',
            lane: chosen as 'heavy' | null,
          },
        }),
      )
      setMessage({
        ok: true,
        text: created.affects_serving_process
          ? `Restart of the ${nameOf(target).toLowerCase()} requested. The process behind this page restarts too, in its turn: if the page stops answering, reload it.`
          : `Restart of the ${nameOf(target).toLowerCase()} requested. Each process comes back within about a minute; several restart one at a time.`,
      })
      await queryClient.invalidateQueries({ queryKey: PROCESS_QUERY_KEY })
    } catch (err) {
      if (err instanceof ApiError && err.status === 429) {
        const d = (err.detail ?? {}) as { retry_after_seconds?: unknown }
        const wait =
          typeof d.retry_after_seconds === 'number'
            ? ` Try again in ${d.retry_after_seconds} seconds.`
            : ''
        setMessage({
          ok: false,
          text: `The ${nameOf(target).toLowerCase()} was restarted a moment ago.${wait}`,
        })
      } else if (err instanceof ApiError && err.status === 501) {
        setMessage({ ok: false, text: postgresOnly(brand.full) })
      } else {
        setMessage({ ok: false, text: `Couldn't request the restart. ${plainError(err).message}` })
      }
    } finally {
      setBusy(false)
      setAsking(null)
    }
  }

  const laneItems = [
    { value: ALL_LANES, label: 'All kinds of jobs' },
    ...list.worker_lanes.map((l) => ({ value: l, label: LANE_NAMES[l] ?? l })),
  ]
  return (
    <>
      <p>
        Restart one part of {brand.full} without access to the server.
        {restartPending &&
          ' Saved changes are waiting for a restart: use the banner at the top of Overview.'}
      </p>
      {!canRestart && (
        <p>
          Restarting isn't possible from here: this server process isn't managed by a container, so
          it declines restart requests. Restart it from wherever it runs.
        </p>
      )}
      <div>
        {list.targets.map((target) => {
          const last = list.requests.find((r) => r.target === target)
          const here = serving.roles.includes(target)
          return (
            <div
              key={target}
              className="tw:flex tw:justify-between tw:items-center tw:gap-4 tw:py-2 tw:px-0"
            >
              <div>
                <strong>{nameOf(target)}</strong>
                <p className="settings__hint">
                  {PROCESS_NAMES[target]?.what}
                  {here && ' Runs in the same process as this page.'} {lastRestart(last)}
                </p>
                {target === 'worker' && list.worker_lanes.length > 0 && (
                  <Select
                    aria-label="Which jobs to restart"
                    items={laneItems}
                    value={lane}
                    disabled={!canRestart}
                    onValueChange={(next: string) => setLane(next)}
                  />
                )}
              </div>
              <Button
                size="small"
                variant="secondary"
                disabled={busy}
                disabledReason={
                  canRestart
                    ? undefined
                    : 'This server process is not managed by a container; restart it where it runs.'
                }
                aria-label={`Restart ${nameOf(target).toLowerCase()}`}
                onClick={() => {
                  setMessage(null)
                  setAsking(target)
                }}
              >
                Restart
              </Button>
            </div>
          )
        })}
      </div>
      <p
        className={message?.ok === false ? 'settings__error' : 'connection__result'}
        role="status"
        aria-live="polite"
      >
        {message?.text}
      </p>
      <ConfirmAction
        open={asking !== null}
        tone="primary"
        title={`Restart the ${asking ? nameOf(asking).toLowerCase() : ''}?`}
        body={
          asking
            ? confirmText(asking, asking === 'worker' && lane !== ALL_LANES ? lane : '', serving)
            : ''
        }
        confirmLabel="Restart"
        busyLabel="Requesting…"
        busy={busy}
        onCancel={() => setAsking(null)}
        onConfirm={() => asking && void restart(asking)}
      />
    </>
  )
}

function ProcessesConnection({ api, client }: { api: ApiClient; client: ServerConfigApi }) {
  const brand = useBrand()
  const overview = useQuery({ queryKey: OVERVIEW_QUERY_KEY, queryFn: client.overview })
  const processes = useQuery({
    queryKey: PROCESS_QUERY_KEY,
    queryFn: () => loadProcesses(api),
    refetchInterval: (query) => {
      const data = query.state.data
      return data && !data.unavailable && data.list.requests.some((r) => recentRestart(r))
        ? 10_000
        : false
    },
  })
  const data = processes.data
  if (!data)
    return (
      <Loading
        failed={processes.isError}
        what="the running processes"
        onRetry={() => void processes.refetch()}
      />
    )
  let status: { tone: ConnectionTone; text: string }
  if (data.unavailable) status = { tone: 'off', text: 'Not available on this server' }
  else if (!data.list.this_process.supervised)
    status = { tone: 'warn', text: "Can't restart from here" }
  else status = { tone: 'ok', text: 'Ready' }
  return (
    <ConnectionCard
      id="card-processes-section"
      title="Restart processes"
      about={`See which parts of ${brand.full} are running and restart one of them if it is stuck.`}
      status={status}
      note={
        data.unavailable ? (
          <p>{postgresOnly(brand.full)}</p>
        ) : (
          <ProcessList
            list={data.list}
            api={api}
            restartPending={!!overview.data?.restart.pending.length}
          />
        )
      }
    />
  )
}

const MODELS_QUERY_KEY = ['server-config', 'code-review-models'] as const
const DEFAULT_MODEL = '__default__'
const OTHER_MODEL = '__other__'
const MODEL_SETTING = 'artifacts.code_review.model'

function SecurityCheckConnection({
  data,
  client,
  api,
}: {
  data: SettingsResponse
  client: ServerConfigApi
  api: ApiClient
}) {
  const queryClient = useQueryClient()
  const models = useQuery({
    queryKey: MODELS_QUERY_KEY,
    queryFn: (): Promise<ModelsResponse> =>
      unwrap(api.GET('/api/admin/artifacts/code-review/models')),
  })
  const saved = text(valueOf(data, MODEL_SETTING))
  const [draft, setDraft] = useState(saved)
  const [other, setOther] = useState(false)
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null)
  const [saving, setSaving] = useState(false)
  useEffect(() => setDraft(saved), [saved])
  const m = models.data
  if (!m)
    return (
      <Loading
        failed={models.isError}
        what="the security check"
        onRetry={() => void models.refetch()}
      />
    )

  const ids = new Set(m.models.map((o) => o.id))
  const known = draft === '' || ids.has(draft)
  const selected = other || !known ? OTHER_MODEL : draft === '' ? DEFAULT_MODEL : draft
  const configured = !!m.provider
  const items = [
    {
      value: DEFAULT_MODEL,
      label: m.default_model
        ? `Default: the main AI model (${m.default_model})`
        : 'Default: the main AI model',
    },
    ...m.models.map((o) => {
      const opt = modelOption(o.id)
      const name = opt.label === o.id ? o.label || o.id : opt.label
      return { value: o.id, label: opt.description ? `${name}: ${opt.description}` : name }
    }),
    { value: OTHER_MODEL, label: 'Other…' },
  ]
  const status: { tone: ConnectionTone; text: string } = configured
    ? { tone: 'off', text: 'Not tested' }
    : { tone: 'warn', text: 'AI not set up' }
  const source = !configured
    ? 'No AI provider is set up, so the security check cannot run yet. Add the AI key first.'
    : m.source === 'provider'
      ? 'These are the models your AI provider offers.'
      : m.models.length
        ? 'Your AI provider could not list its models, so these are suggestions. Test a model before saving it.'
        : 'Your AI provider could not list its models. Choose Other and type the model name, then test it.'

  const save = async () => {
    setSaving(true)
    setMessage(null)
    try {
      await client.save({ artifacts: { code_review: { model: draft } } }, [])
      await queryClient.invalidateQueries({ queryKey: ['server-config'] })
      setMessage({
        ok: true,
        text: draft
          ? 'Security check model saved.'
          : 'Security check model saved. The check uses the main AI model.',
      })
    } catch (err) {
      setMessage({ ok: false, text: `Not saved. ${plainError(err).message}` })
    } finally {
      setSaving(false)
    }
  }

  return (
    <TrackedConnectionCard
      id="card-cfg-s-artifacts"
      ready={configured}
      config={fingerprint(draft)}
      title="Artifact security check"
      about="Before live data reaches an artifact's script, an AI model checks the code. Pick which model does it."
      status={status}
      note={
        <WriteControls>
          <p>{source}</p>
          <label className="settings__label" htmlFor="security-check-model">
            Model for the security check
          </label>
          <Select
            id="security-check-model"
            aria-label="Model for the security check"
            items={items}
            value={selected}
            onValueChange={(next: string) => {
              setMessage(null)
              if (next === OTHER_MODEL) {
                setOther(true)
                return
              }
              setOther(false)
              setDraft(next === DEFAULT_MODEL ? '' : next)
            }}
          />
          {selected === OTHER_MODEL && (
            <TextInput
              aria-label="Other model name"
              value={draft}
              placeholder="Model name, exactly as your AI provider writes it"
              onValueChange={(next: string) => {
                setMessage(null)
                setDraft(next.trim())
              }}
            />
          )}
          <div>
            <Button
              size="small"
              disabled={saving}
              disabledReason={draft === saved ? 'Pick a different model first.' : undefined}
              onClick={() => void save()}
            >
              {saving ? 'Saving…' : 'Save model'}
            </Button>
          </div>
          <p className="settings__hint">A model that fails a test call is not saved.</p>
          <p
            className={message?.ok === false ? 'settings__error' : 'connection__result'}
            role="status"
            aria-live="polite"
          >
            {message?.text}
          </p>
        </WriteControls>
      }
      test={{
        label: 'Test model',
        blockedReason: configured ? undefined : 'Add the AI key first.',
        run: async () => {
          try {
            const r = await unwrap(
              api.POST('/api/admin/artifacts/code-review/test', { body: { model: draft } }),
            )
            return r.ok
              ? {
                  ok: true,
                  text: `Works${r.model ? ` with ${r.model}` : ''}${r.latency_ms ? ` (${r.latency_ms} ms)` : ''}.`,
                }
              : { ok: false, text: r.detail || 'The test call failed.' }
          } catch (err) {
            return { ok: false, text: `The test could not run. ${plainError(err).message}` }
          }
        },
      }}
    />
  )
}

const SUMMARIES_QUERY_KEY = ['server-config', 'artifact-summaries'] as const

function SummariesConnection({ api }: { api: ApiClient }) {
  const brand = useBrand()
  const queryClient = useQueryClient()
  const summaries = useQuery({
    queryKey: SUMMARIES_QUERY_KEY,
    queryFn: (): Promise<SummariesResponse> => unwrap(api.GET('/api/admin/artifacts/summaries')),
  })
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null)
  const s = summaries.data
  if (!s)
    return (
      <Loading
        failed={summaries.isError}
        what="artifact summaries"
        onRetry={() => void summaries.refetch()}
      />
    )

  const model = s.model
  const modelText = model.configured
    ? `${model.model || 'The provider default'} from ${model.provider || 'the AI provider'}${model.endpoint ? ` at ${model.endpoint}` : ''}`
    : 'No AI model is set up yet'
  let status: { tone: ConnectionTone; text: string }
  if (!s.llm_enabled) status = { tone: 'off', text: 'Off' }
  else if (!model.configured) status = { tone: 'bad', text: 'On, but no AI model' }
  else status = { tone: 'ok', text: 'On' }

  const set = async (on: boolean) => {
    setBusy(true)
    setMessage(null)
    try {
      await unwrap(api.PUT('/api/admin/artifacts/summaries', { body: { llm_enabled: on } }))
      await queryClient.invalidateQueries({ queryKey: SUMMARIES_QUERY_KEY })
      setMessage({
        ok: true,
        text: on ? 'Automatic summaries are on.' : 'Automatic summaries are off.',
      })
    } catch (err) {
      setMessage({ ok: false, text: `Not saved. ${plainError(err).message}` })
    } finally {
      setBusy(false)
    }
  }

  return (
    <ConnectionCard
      id="card-artifact-summaries-section"
      title="Artifact summaries"
      about={`When someone publishes an artifact version without a summary, ${brand.full} can write a short one with keywords. Summaries people wrote themselves are never replaced.`}
      status={status}
      facts={[{ label: 'Model used', value: modelText }]}
      note={
        <WriteControls>
          <Switch
            checked={s.llm_enabled}
            disabled={busy || !!s.locked_by_env}
            aria-label="Write missing summaries automatically"
            onCheckedChange={(on: boolean) => void set(on)}
          >
            Write missing summaries automatically
          </Switch>
          {s.locked_by_env && (
            <p className="settings__hint">
              Set on the server ({s.locked_by_env}). Ask whoever runs it to change it.
            </p>
          )}
          <p className="settings__hint">
            The artifact's text is sent to the model shown here. People who can edit a summary can
            always press "Generate with AI" in its editor, with this switch on or off.
          </p>
          {!model.configured && (
            <p>Set up the AI key in the AI area first, or no summary can be written.</p>
          )}
          <p
            className={message?.ok === false ? 'settings__error' : 'connection__result'}
            role="status"
            aria-live="polite"
          >
            {message?.text}
          </p>
        </WriteControls>
      }
    />
  )
}

type GuestAction = 'end' | 'rotate'

const guestActions = (
  brandName: string,
): Record<
  GuestAction,
  { label: string; title: string; body: string; confirm: string; done: string }
> => ({
  end: {
    label: 'End all guest sessions',
    title: 'End every artifact guest session?',
    body: 'Every guest on every artifact is signed out at once, and every unused sign-in code and link stops working. Guests keep their invitations and can sign in again. Members are not affected.',
    confirm: 'End all guest sessions',
    done: 'Every guest session and unused sign-in code has ended.',
  },
  rotate: {
    label: 'Replace guest sign-in key',
    title: 'Replace the guest sign-in key?',
    body: `${brandName} makes a new key and never shows it. Every guest session and every unused sign-in code and link ends at once; guests sign in again with a new code. Members are not affected.`,
    confirm: 'Replace key',
    done: 'The guest sign-in key was replaced and every guest session has ended.',
  },
})

function GuestAccessConnection({ api, allowed }: { api: ApiClient; allowed: boolean }) {
  const actions = guestActions(useBrand().full)
  const [asking, setAsking] = useState<GuestAction | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const run = async (action: GuestAction) => {
    setBusy(true)
    setError(null)
    try {
      if (action === 'end') await unwrap(api.POST('/api/admin/artifact-guests/end-sessions'))
      else await unwrap(api.POST('/api/admin/artifact-guests/challenge-key/rotate'))
      setAsking(null)
      toast.success(actions[action].done)
    } catch (err) {
      setError(plainError(err).message)
    } finally {
      setBusy(false)
    }
  }
  const open = asking ? actions[asking] : null
  return (
    <ConnectionCard
      id="card-artifact-guests"
      title="Artifact guests"
      about="People outside your organization invited to one artifact sign in with a code sent by email. Use these if a guest sign-in may have leaked or guests must leave at once."
      status={allowed ? { tone: 'ok', text: 'On' } : { tone: 'off', text: 'Off' }}
      note={
        <WriteControls>
          <div className="tw:flex tw:flex-wrap tw:gap-2">
            {(Object.keys(actions) as GuestAction[]).map((action) => (
              <Button
                key={action}
                variant="danger"
                size="small"
                disabled={busy}
                disabledReason={busy ? 'Wait until the current action finishes.' : undefined}
                onClick={() => {
                  setError(null)
                  setAsking(action)
                }}
              >
                {actions[action].label}
              </Button>
            ))}
          </div>
          {open && asking && (
            <ConfirmAction
              open
              tone="danger"
              title={open.title}
              body={open.body}
              confirmLabel={open.confirm}
              busy={busy}
              error={error ?? undefined}
              onCancel={() => setAsking(null)}
              onConfirm={() => void run(asking)}
            />
          )}
        </WriteControls>
      }
    />
  )
}

export const operationsModules: ConnectionModule[] = [
  {
    area: 'server',
    replaces: ['processes-section'],
    render: ({ api, client }) => <ProcessesConnection api={api} client={client} />,
  },
  {
    area: 'integrations',
    replaces: ['cfg-s-artifacts'],
    render: ({ data, client, api }) => (
      <SecurityCheckConnection data={data} client={client} api={api} />
    ),
  },
  {
    area: 'integrations',
    replaces: ['artifact-summaries-section'],
    render: ({ api }) => <SummariesConnection api={api} />,
  },
  {
    area: 'integrations',
    replaces: [],
    render: ({ data, api }) =>
      valueOf(data, 'features.artifact_guests') === true ? (
        <GuestAccessConnection
          api={api}
          allowed={valueOf(data, 'features.artifact_guests_enabled') !== false}
        />
      ) : null,
  },
]
