import {
  Badge,
  Button,
  ClipboardButton,
  Label,
  NumberInput,
  Select,
  TextInput,
  type SelectItem,
} from '@keboola/design'
import { useMemo, useState } from 'react'
import { useNavigate } from '@tanstack/react-router'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { ApiClient } from '../../api/client'
import { ApiError } from '../../api/errors'
import {
  ConfirmAction,
  FactList,
  IndexBody,
  Note,
  type Column,
  type DetailSection,
  type Fact,
} from '../../patterns'
import { useAppToast } from '../../components/Toaster'
import { asBroadShareConfirmation, dataAppDetailApi } from './api'
import { handoffPrompt } from './handoff'
import type {
  DataAppDeployment,
  DataAppDetail,
  DataAppPatchResult,
  DataAppSecret,
  DataAppTable,
} from './types'

export const DETAIL_QUERY_KEY = (slug: string) => ['data-app', slug]
export const LOGS_QUERY_KEY = (slug: string) => ['data-app-logs', slug]
export const SECRETS_QUERY_KEY = (slug: string) => ['data-app-secrets', slug]
export const DEPLOYMENTS_QUERY_KEY = (slug: string) => ['data-app-deployments', slug]
export const TABLES_QUERY_KEY = (slug: string) => ['data-app-tables', slug]
export const READINESS_QUERY_KEY = (slug: string) => ['data-app-readiness', slug]

const VISIBILITY_LABEL: Record<DataAppDetail['visibility'], string> = {
  private: 'Private',
  shared: 'Specific groups',
  workspace: 'Everyone',
}

const IDENTITY_OPTIONS: SelectItem[] = [
  { value: 'owner', label: "Owner — runs under the app owner's grants" },
  { value: 'viewer', label: "Viewer — runs under each viewer's own grants" },
]

function identityNoteOwner(ownerEmail: string): string {
  return (
    "Viewers see data under the app owner's grants (" +
    ownerEmail +
    '). Sharing this app publishes what it fetches.'
  )
}
const IDENTITY_NOTE_VIEWER = 'Each viewer sees only what their own grants allow (admins included).'

function errMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error)
}

interface SectionsContext {
  api: ApiClient
  canManage: boolean
  isAdmin: boolean
}

function ReadinessChip({ api, app }: { api: ApiClient; app: DataAppDetail }) {
  const client = useMemo(() => dataAppDetailApi(api), [api])
  const [shown, setShown] = useState(false)
  const readiness = useQuery({
    queryKey: READINESS_QUERY_KEY(app.slug),
    queryFn: () => client.readiness(app.slug),
    enabled: shown,
  })
  return (
    <span className="tw:inline-flex tw:items-center tw:gap-2">
      {shown && readiness.data && (
        <Badge variant="pill" color={readiness.data.ready ? 'green-inverse' : 'gray-inverse'}>
          {readiness.data.ready ? 'ready' : 'not ready'}
        </Badge>
      )}
      <Button
        type="button"
        variant="outline"
        size="small"
        onClick={() => {
          setShown(true)
          void readiness.refetch()
        }}
      >
        Refresh
      </Button>
    </span>
  )
}

export function factsSection(app: DataAppDetail, api?: ApiClient): DetailSection {
  const facts: Fact[] = [
    { label: 'Slug', value: <code>{app.slug}</code> },
    {
      label: 'State',
      value:
        app.kind === 'linked' ? (
          <Badge variant="pill" color="gray-inverse">
            linked
          </Badge>
        ) : (
          <span className="tw:inline-flex tw:items-center tw:gap-2">
            <Badge
              variant="pill"
              color={app.state === 'running' ? 'green-inverse' : 'gray-inverse'}
            >
              {app.state}
            </Badge>
            {api && <ReadinessChip api={api} app={app} />}
          </span>
        ),
    },
  ]
  if (app.state_detail) facts.push({ label: 'Error', value: app.state_detail, tone: 'warn' })
  facts.push({
    label: app.kind === 'linked' ? 'Source' : 'Owner',
    value: app.kind === 'linked' ? 'Keboola' : app.owner_email,
  })
  facts.push({ label: 'Description', value: app.effective_description || '—' })
  if (app.kind !== 'linked') {
    facts.push({
      label: 'Deployed SHA',
      value: <code>{(app.deployed_sha || '—').slice(0, 12)}</code>,
    })
  }
  facts.push({
    label: 'URL',
    value: app.reachable ? (
      <a href={app.url} target="_blank" rel="noopener noreferrer">
        {app.url} ↗
      </a>
    ) : (
      <code>{app.url}</code>
    ),
  })
  facts.push({
    label: 'Sharing',
    value: (
      <Badge variant="pill" color={app.visibility === 'private' ? 'gray-inverse' : 'blue-inverse'}>
        {VISIBILITY_LABEL[app.visibility]}
      </Badge>
    ),
  })
  if (app.data_package_ids.length > 0) {
    facts.push({
      label: 'Data packages',
      value: app.data_package_ids.map((id, i) => (
        <span key={id}>
          <code>{id}</code>
          {i < app.data_package_ids.length - 1 ? ' ' : ''}
        </span>
      )),
    })
  }
  return { id: 'facts', title: 'Details', body: <FactList facts={facts} layout="grid" /> }
}

function HandoffSection({ app }: { app: DataAppDetail }) {
  const prompt = handoffPrompt(app.slug, app.data_package_ids)
  return (
    <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-3">
      <ClipboardButton text={prompt} tooltip="Copied — paste into Claude Code" variant="secondary">
        Open in your local AI
      </ClipboardButton>
      <span className="tw:text-sm tw:text-muted-foreground">
        Copies a prompt to your clipboard — paste it into your own Claude Code session.
      </span>
    </div>
  )
}

function IdentitySection({
  api,
  app,
  canEdit,
}: {
  api: ApiClient
  app: DataAppDetail
  canEdit: boolean
}) {
  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      <Note tone="neutral">
        {app.data_identity === 'viewer' ? IDENTITY_NOTE_VIEWER : identityNoteOwner(app.owner_email)}
      </Note>
      {canEdit && <IdentityForm api={api} app={app} />}
    </div>
  )
}

function IdentityForm({ api, app }: { api: ApiClient; app: DataAppDetail }) {
  const client = useMemo(() => dataAppDetailApi(api), [api])
  const queryClient = useQueryClient()
  const [value, setValue] = useState<'owner' | 'viewer'>(app.data_identity)
  const [serverValue, setServerValue] = useState(app.data_identity)
  if (serverValue !== app.data_identity) {
    setServerValue(app.data_identity)
    setValue(app.data_identity)
  }
  const [confirmation, setConfirmation] = useState<{
    hint: string
    identity: 'owner' | 'viewer'
  } | null>(null)
  const [result, setResult] = useState<{ message: string; error: boolean } | null>(null)

  const patch = useMutation({
    mutationFn: (vars: { identity: 'owner' | 'viewer'; confirmBroadShare: boolean }) =>
      client.patch(app.slug, {
        data_identity: vars.identity,
        confirm_broad_share: vars.confirmBroadShare,
      }),
    onSuccess: (patched: DataAppPatchResult) => {
      setConfirmation(null)
      const redeploy = (patched.redeploy ?? {}) as {
        triggered?: boolean
        ok?: boolean
        detail?: string
      }
      if (!redeploy.triggered) {
        setResult({ message: 'Saved. No redeploy was needed.', error: false })
      } else if (redeploy.ok) {
        setResult({ message: 'Saved — redeploy triggered.', error: false })
      } else {
        setResult({
          message:
            'Saved, but the redeploy failed' + (redeploy.detail ? ': ' + redeploy.detail : '.'),
          error: true,
        })
      }
      void queryClient.invalidateQueries({ queryKey: DETAIL_QUERY_KEY(app.slug) })
    },
    onError: (error: unknown, vars) => {
      const needed = asBroadShareConfirmation(error)
      if (needed) {
        setConfirmation({ hint: needed.hint, identity: vars.identity })
        return
      }
      if (error instanceof ApiError && error.status === 501) {
        setResult({ message: 'Requires the Postgres app-state backend.', error: true })
        return
      }
      setResult({ message: 'Failed: ' + errMessage(error), error: true })
    },
  })

  return (
    <>
      <form
        className="tw:flex tw:flex-wrap tw:items-end tw:gap-3"
        onSubmit={(e) => {
          e.preventDefault()
          setResult(null)
          setConfirmation(null)
          patch.mutate({ identity: value, confirmBroadShare: false })
        }}
      >
        <div className="tw:flex tw:min-w-64 tw:flex-col tw:gap-1">
          <Label htmlFor="dda-identity">Data identity</Label>
          <Select
            id="dda-identity"
            items={IDENTITY_OPTIONS}
            value={value}
            onValueChange={(next) => setValue(next as 'owner' | 'viewer')}
          />
        </div>
        <Button type="submit" variant="primary" disabled={patch.isPending}>
          Save
        </Button>
      </form>
      {result && <Note tone={result.error ? 'warn' : 'neutral'}>{result.message}</Note>}
      <ConfirmAction
        open={confirmation !== null}
        title="This change needs confirmation"
        body={confirmation?.hint}
        confirmLabel="Proceed anyway"
        busy={patch.isPending}
        tone="danger"
        onCancel={() => setConfirmation(null)}
        onConfirm={() =>
          confirmation && patch.mutate({ identity: confirmation.identity, confirmBroadShare: true })
        }
      />
    </>
  )
}

function ActionsSection({ api, app }: { api: ApiClient; app: DataAppDetail }) {
  const client = useMemo(() => dataAppDetailApi(api), [api])
  const queryClient = useQueryClient()
  const toast = useAppToast()
  const invalidate = () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: DETAIL_QUERY_KEY(app.slug) }),
      queryClient.invalidateQueries({ queryKey: LOGS_QUERY_KEY(app.slug) }),
    ])

  const deploy = useMutation({
    mutationFn: () => client.deploy(app.slug, app.is_draft === true),
    onSuccess: () => {
      toast('Deployed', 'success')
      return invalidate()
    },
    onError: (e: unknown) => toast('Failed: ' + errMessage(e), 'error'),
  })
  const stop = useMutation({
    mutationFn: () => client.stop(app.slug),
    onSuccess: () => {
      toast('Stopped', 'success')
      return invalidate()
    },
    onError: (e: unknown) => toast('Failed: ' + errMessage(e), 'error'),
  })

  return (
    <div>
      <div className="tw:flex tw:flex-wrap tw:gap-2">
        <Button
          type="button"
          variant="primary"
          disabled={deploy.isPending}
          onClick={() => deploy.mutate()}
        >
          {deploy.isPending ? 'Working…' : 'Deploy'}
        </Button>
        <Button
          type="button"
          variant="secondary"
          disabled={stop.isPending}
          onClick={() => stop.mutate()}
        >
          {stop.isPending ? 'Working…' : 'Stop'}
        </Button>
      </div>
    </div>
  )
}

function LogsSection({ api, slug }: { api: ApiClient; slug: string }) {
  const client = useMemo(() => dataAppDetailApi(api), [api])
  const logs = useQuery({
    queryKey: LOGS_QUERY_KEY(slug),
    queryFn: () => client.logs(slug, 200),
  })
  let text: string
  if (logs.isPending) text = 'Loading…'
  else if (logs.isError) text = 'Failed to load logs: ' + errMessage(logs.error)
  else text = logs.data.logs || '(no logs yet)'
  return (
    <pre className="tw:m-0 tw:max-h-96 tw:overflow-auto tw:whitespace-pre-wrap tw:break-all tw:rounded-md tw:bg-muted tw:p-3 tw:font-mono tw:text-xs">
      {text}
    </pre>
  )
}

function DescriptionOverrideSection({ api, app }: { api: ApiClient; app: DataAppDetail }) {
  const client = useMemo(() => dataAppDetailApi(api), [api])
  const queryClient = useQueryClient()
  const toast = useAppToast()
  const [value, setValue] = useState(app.description_override ?? '')

  const patch = useMutation({
    mutationFn: () => client.patch(app.slug, { description: value, confirm_broad_share: false }),
    onSuccess: () => {
      toast('Saved', 'success')
      return queryClient.invalidateQueries({ queryKey: DETAIL_QUERY_KEY(app.slug) })
    },
    onError: (e: unknown) => toast('Failed: ' + errMessage(e), 'error'),
  })

  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        The ingest sync refreshes this app&apos;s description; a value here pins your own and
        won&apos;t be clobbered.
      </p>
      <form
        className="tw:flex tw:flex-wrap tw:items-center tw:gap-3"
        onSubmit={(e) => {
          e.preventDefault()
          patch.mutate()
        }}
      >
        <TextInput
          aria-label="Description override"
          value={value}
          placeholder="Custom description…"
          onValueChange={setValue}
          className="tw:min-w-64 tw:flex-1"
        />
        <Button type="submit" variant="primary" disabled={patch.isPending}>
          Save
        </Button>
      </form>
    </div>
  )
}

const SLEEP_MODE_OPTIONS: SelectItem[] = [
  { value: 'recreate', label: 'Recreate — rebuilds the idle container on the next request' },
  { value: 'pause', label: 'Pause — freezes it and resumes faster' },
]

const SIZE_OPTIONS: SelectItem[] = [
  { value: 'xsmall', label: 'Xsmall — 512m / 0.5 CPU' },
  { value: 'small', label: 'Small — 1g / 1 CPU' },
  { value: 'medium', label: 'Medium — 2g / 2 CPU' },
  { value: 'large', label: 'Large — 4g / 4 CPU' },
]

function SettingsSection({
  api,
  app,
  isAdmin,
}: {
  api: ApiClient
  app: DataAppDetail
  isAdmin: boolean
}) {
  const client = useMemo(() => dataAppDetailApi(api), [api])
  const queryClient = useQueryClient()
  const toast = useAppToast()
  const [idleTimeout, setIdleTimeout] = useState(app.idle_timeout_s ?? 1800)
  const [sleepMode, setSleepMode] = useState(app.sleep_mode ?? 'recreate')
  const [size, setSize] = useState(app.size ?? '')

  const patch = useMutation({
    mutationFn: () =>
      client.patch(app.slug, {
        idle_timeout_s: idleTimeout,
        sleep_mode: sleepMode as 'recreate' | 'pause',
        ...(isAdmin && size ? { size } : {}),
        confirm_broad_share: false,
      }),
    onSuccess: () => {
      toast('Settings saved', 'success')
      return queryClient.invalidateQueries({ queryKey: DETAIL_QUERY_KEY(app.slug) })
    },
    onError: (e: unknown) => toast('Failed: ' + errMessage(e), 'error'),
  })

  return (
    <form
      className="tw:flex tw:flex-col tw:gap-4"
      onSubmit={(e) => {
        e.preventDefault()
        patch.mutate()
      }}
    >
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        Idle timeout and sleep mode apply live. Size is baked into the container, so it takes effect
        after a redeploy.
      </p>
      <div className="tw:flex tw:flex-wrap tw:gap-4">
        <div className="tw:flex tw:min-w-64 tw:flex-col tw:gap-1">
          <Label htmlFor="dda-idle-timeout">Idle timeout (seconds)</Label>
          <NumberInput
            id="dda-idle-timeout"
            value={idleTimeout}
            onValueChange={(v) => setIdleTimeout(Number(v) || 0)}
          />
        </div>
        <div className="tw:flex tw:min-w-64 tw:flex-col tw:gap-1">
          <Label htmlFor="dda-sleep-mode">Sleep mode</Label>
          <Select
            id="dda-sleep-mode"
            items={SLEEP_MODE_OPTIONS}
            value={sleepMode}
            onValueChange={setSleepMode}
          />
        </div>
        <div className="tw:flex tw:min-w-64 tw:flex-col tw:gap-1">
          <Label htmlFor="dda-size">Size</Label>
          {isAdmin ? (
            <Select id="dda-size" items={SIZE_OPTIONS} value={size} onValueChange={setSize} />
          ) : (
            <span className="tw:text-sm">
              {app.resources ? `${app.resources.memory} / ${app.resources.cpus ?? '—'} CPU` : '—'}
            </span>
          )}
        </div>
      </div>
      <div>
        <Button type="submit" variant="primary" disabled={patch.isPending}>
          Save settings
        </Button>
      </div>
    </form>
  )
}

function SecretsSection({ api, app }: { api: ApiClient; app: DataAppDetail }) {
  const client = useMemo(() => dataAppDetailApi(api), [api])
  const queryClient = useQueryClient()
  const toast = useAppToast()
  const [name, setName] = useState('')
  const [value, setValue] = useState('')

  const list = useQuery({
    queryKey: SECRETS_QUERY_KEY(app.slug),
    queryFn: () => client.secrets(app.slug),
  })

  const invalidate = () => queryClient.invalidateQueries({ queryKey: SECRETS_QUERY_KEY(app.slug) })

  const set = useMutation({
    mutationFn: () => client.setSecret(app.slug, name, value),
    onSuccess: () => {
      setName('')
      setValue('')
      toast('Secret saved', 'success')
      return invalidate()
    },
    onError: (e: unknown) => toast('Failed: ' + errMessage(e), 'error'),
  })

  const unset = useMutation({
    mutationFn: (secretName: string) => client.unsetSecret(app.slug, secretName),
    onSuccess: () => {
      toast('Secret removed', 'success')
      return invalidate()
    },
    onError: (e: unknown) => toast('Failed: ' + errMessage(e), 'error'),
  })

  const columns: Column<DataAppSecret>[] = [
    { id: 'name', header: 'Name', cell: (s) => <code>{s.name}</code> },
    { id: 'updated', header: 'Updated', cell: (s) => s.updated_at ?? '—' },
    {
      id: 'actions',
      header: '',
      cell: (s) => (
        <Button
          type="button"
          variant="outline"
          size="small"
          disabled={unset.isPending}
          onClick={() => unset.mutate(s.name)}
        >
          Remove
        </Button>
      ),
    },
  ]

  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        Encrypted and write-only: values are never shown again, only their names and when they last
        changed. A running app keeps the old value until it is redeployed.
      </p>
      <IndexBody
        columns={columns}
        rows={list.data?.secrets ?? []}
        rowKey={(s) => s.name}
        state={list.isPending ? 'loading' : 'ready'}
        tableClassName="ds-table"
        messages={{ loading: 'Loading…', empty: 'No secrets yet.' }}
        view="table"
      />
      <form
        className="tw:flex tw:flex-wrap tw:items-end tw:gap-3"
        onSubmit={(e) => {
          e.preventDefault()
          set.mutate()
        }}
      >
        <div className="tw:flex tw:min-w-48 tw:flex-col tw:gap-1">
          <Label htmlFor="dda-secret-name">Name</Label>
          <TextInput
            id="dda-secret-name"
            value={name}
            onValueChange={setName}
            placeholder="API_KEY"
          />
        </div>
        <div className="tw:flex tw:min-w-48 tw:flex-col tw:gap-1">
          <Label htmlFor="dda-secret-value">Value</Label>
          <TextInput id="dda-secret-value" type="password" value={value} onValueChange={setValue} />
        </div>
        <Button type="submit" variant="primary" disabled={set.isPending || !name || !value}>
          Save secret
        </Button>
      </form>
    </div>
  )
}

function DeploymentsSection({ api, app }: { api: ApiClient; app: DataAppDetail }) {
  const client = useMemo(() => dataAppDetailApi(api), [api])
  const queryClient = useQueryClient()
  const toast = useAppToast()

  const list = useQuery({
    queryKey: DEPLOYMENTS_QUERY_KEY(app.slug),
    queryFn: () => client.deployments(app.slug),
  })

  const rollback = useMutation({
    mutationFn: (deploymentId: string) => client.rollback(app.slug, deploymentId),
    onSuccess: () => {
      toast('Rollback triggered', 'success')
      return Promise.all([
        queryClient.invalidateQueries({ queryKey: DEPLOYMENTS_QUERY_KEY(app.slug) }),
        queryClient.invalidateQueries({ queryKey: DETAIL_QUERY_KEY(app.slug) }),
      ])
    },
    onError: (e: unknown) => toast('Failed: ' + errMessage(e), 'error'),
  })

  const columns: Column<DataAppDeployment>[] = [
    { id: 'state', header: 'State', cell: (d) => d.state },
    { id: 'commit', header: 'Commit', cell: (d) => <code>{(d.sha || '—').slice(0, 12)}</code> },
    { id: 'trigger', header: 'Trigger', cell: (d) => d.trigger },
    { id: 'started', header: 'Started', cell: (d) => d.started_at ?? '—' },
    { id: 'finished', header: 'Finished', cell: (d) => d.finished_at ?? '—' },
    {
      id: 'actions',
      header: '',
      cell: (d) =>
        !app.is_draft && (d.state === 'succeeded' || d.state === 'superseded') ? (
          <Button
            type="button"
            variant="outline"
            size="small"
            disabled={rollback.isPending}
            onClick={() => rollback.mutate(d.id)}
          >
            Roll back
          </Button>
        ) : null,
    },
  ]

  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        Newest first.{' '}
        {app.is_draft
          ? 'A draft records no commit, so there is nothing to roll back to.'
          : 'Roll back to redeploy the commit of an earlier production deployment.'}
      </p>
      <IndexBody
        columns={columns}
        rows={list.data?.deployments ?? []}
        rowKey={(d) => d.id}
        state={list.isPending ? 'loading' : 'ready'}
        tableClassName="ds-table"
        messages={{ loading: 'Loading…', empty: 'No deployments yet.' }}
        view="table"
      />
    </div>
  )
}

function DataTablesSection({ api, app }: { api: ApiClient; app: DataAppDetail }) {
  const client = useMemo(() => dataAppDetailApi(api), [api])
  const list = useQuery({
    queryKey: TABLES_QUERY_KEY(app.slug),
    queryFn: () => client.tables(app.slug),
  })

  const columns: Column<DataAppTable>[] = [
    { id: 'table', header: 'Table', cell: (t) => <code>{t.table_name}</code> },
    { id: 'columns', header: 'Columns', cell: (t) => (t.columns || []).join(', ') },
    { id: 'rows', header: 'Rows', className: 'num', cell: (t) => t.row_count },
  ]

  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        Tables this app declares and appends to. Read-only here: declaring and appending is done by
        the app or the CLI.
      </p>
      <IndexBody
        columns={columns}
        rows={list.data?.tables ?? []}
        rowKey={(t) => t.id}
        state={list.isPending ? 'loading' : 'ready'}
        tableClassName="ds-table"
        messages={{ loading: 'Loading…', empty: 'No tables declared yet.' }}
        view="table"
      />
    </div>
  )
}

function DeleteSection({ api, app }: { api: ApiClient; app: DataAppDetail }) {
  const client = useMemo(() => dataAppDetailApi(api), [api])
  const toast = useAppToast()
  const navigate = useNavigate()
  const [open, setOpen] = useState(false)
  const [typed, setTyped] = useState('')

  const remove = useMutation({
    mutationFn: () => client.remove(app.slug),
    onSuccess: () => {
      toast('App deleted', 'success')
      void navigate({ to: '/apps' })
    },
    onError: (e: unknown) => {
      toast('Failed: ' + errMessage(e), 'error')
      setOpen(false)
    },
  })

  return (
    <div>
      <Button type="button" variant="danger" onClick={() => setOpen(true)}>
        Delete
      </Button>
      <ConfirmAction
        open={open}
        title={`Delete "${app.name}"?`}
        body="This permanently removes the app, its deployments, secrets and files. Type the app's slug to confirm."
        confirmLabel="Delete"
        busyLabel="Deleting…"
        busy={remove.isPending}
        confirmDisabled={typed !== app.slug}
        tone="danger"
        onCancel={() => {
          setOpen(false)
          setTyped('')
        }}
        onConfirm={() => remove.mutate()}
      >
        <TextInput
          aria-label="Type the app's slug to confirm"
          value={typed}
          onValueChange={setTyped}
          placeholder={app.slug}
        />
      </ConfirmAction>
    </div>
  )
}

export function mainSections(app: DataAppDetail, ctx: SectionsContext): DetailSection[] {
  const sections: DetailSection[] = [
    { id: 'handoff', title: 'Open in your local AI', body: <HandoffSection app={app} /> },
  ]
  if (app.kind === 'hosted') {
    sections.push({
      id: 'identity',
      title: 'Data identity',
      body: <IdentitySection api={ctx.api} app={app} canEdit={ctx.canManage && !app.is_draft} />,
    })
  }
  if (ctx.canManage && app.kind === 'hosted') {
    sections.push({
      id: 'actions',
      title: 'Actions',
      body: <ActionsSection api={ctx.api} app={app} />,
    })
    sections.push({
      id: 'settings',
      title: 'Runtime settings',
      body: <SettingsSection api={ctx.api} app={app} isAdmin={ctx.isAdmin} />,
    })
    if (!app.is_draft) {
      sections.push({
        id: 'secrets',
        title: 'Secrets',
        body: <SecretsSection api={ctx.api} app={app} />,
      })
    }
    sections.push({
      id: 'deployments',
      title: 'Deployments',
      body: <DeploymentsSection api={ctx.api} app={app} />,
    })
    if (!app.is_draft) {
      sections.push({
        id: 'data-tables',
        title: 'App-owned tables',
        body: <DataTablesSection api={ctx.api} app={app} />,
      })
    }
    sections.push({
      id: 'logs',
      title: 'Logs',
      body: <LogsSection api={ctx.api} slug={app.slug} />,
    })
    sections.push({
      id: 'delete',
      title: 'Delete',
      body: <DeleteSection api={ctx.api} app={app} />,
    })
  }
  if (ctx.canManage && app.kind === 'linked') {
    sections.push({
      id: 'description-override',
      title: 'Description override',
      body: <DescriptionOverrideSection api={ctx.api} app={app} />,
    })
  }
  return sections
}

export function asideSections(app: DataAppDetail, api?: ApiClient): DetailSection[] {
  return [factsSection(app, api)]
}
