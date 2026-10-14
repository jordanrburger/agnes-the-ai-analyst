import { Badge, Button, FileUpload, Label, TextInput } from '@keboola/design'
import { useMemo, useState, type ReactNode } from 'react'
import { useNavigate } from '@tanstack/react-router'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { ApiClient } from '../../api/client'
import { ApiError } from '../../api/errors'
import {
  CodeBlock,
  ConfirmAction,
  FactList,
  IndexBody,
  ResultDialog,
  StateView,
  type Column,
  type DetailSection,
  type Fact,
} from '../../patterns'
import { toast } from '../../patterns/toast'
import type { FormSections, SelectOption } from '../../patterns/FormPage'
import { asBroadShareConfirmation, dataAppDetailApi } from './api'
import {
  DEPLOYMENT_DETAIL_QUERY_KEY,
  DEPLOYMENTS_QUERY_KEY,
  DETAIL_QUERY_KEY,
  LOGS_QUERY_KEY,
  READINESS_QUERY_KEY,
  SECRETS_QUERY_KEY,
  TABLES_QUERY_KEY,
  FILES_QUERY_KEY,
} from './keys'
import type {
  DataAppDeployment,
  DataAppDeploymentDetail,
  DataAppDetail,
  DataAppFile,
  DataAppPatchResult,
  DataAppSecret,
  DataAppTable,
} from './types'

const IDENTITY_OPTIONS: SelectOption[] = [
  { value: 'owner', label: "Owner — runs under the app owner's grants" },
  { value: 'viewer', label: "Viewer — runs under each viewer's own grants" },
]

const SLEEP_MODE_OPTIONS: SelectOption[] = [
  { value: 'recreate', label: 'Recreate' },
  { value: 'pause', label: 'Pause' },
]

const SLEEP_MODE_HELP =
  'Recreate removes the idle container and rebuilds it on the next request. Pause freezes it and resumes faster.'

const SIZE_OPTIONS: SelectOption[] = [
  { value: 'xsmall', label: 'Xsmall — 512 MiB memory, 0.5 CPU' },
  { value: 'small', label: 'Small — 1 GiB memory, 1 CPU' },
  { value: 'medium', label: 'Medium — 2 GiB memory, 2 CPUs' },
  { value: 'large', label: 'Large — 4 GiB memory, 4 CPUs' },
]

const IDLE_TIMEOUT_MIN = 300
const IDLE_TIMEOUT_MAX = 86400

interface EnvRow {
  name: string
  value: string
}

function parseEnv(raw: string | null | undefined): EnvRow[] {
  if (!raw) return []
  try {
    const obj: unknown = JSON.parse(raw)
    if (!obj || typeof obj !== 'object') return []
    return Object.entries(obj as Record<string, unknown>).map(([name, value]) => ({
      name,
      value: typeof value === 'string' ? value : String(value),
    }))
  } catch {
    return []
  }
}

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

function isImageFile(name: string): boolean {
  return /\.(png|jpe?g|gif|webp|svg|bmp)$/i.test(name)
}

interface SectionsContext {
  api: ApiClient
  canManage: boolean
  isAdmin: boolean
  form: FormSections
}

export function factsSection(app: DataAppDetail): DetailSection {
  const facts: Fact[] = [{ label: 'Slug', value: <code>{app.slug}</code> }]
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
  return {
    id: 'facts',
    title: 'Details',
    frame: true,
    body: <FactList facts={facts} layout="grid" />,
  }
}

function IdentitySection({
  api,
  app,
  canEdit,
  form,
}: {
  api: ApiClient
  app: DataAppDetail
  canEdit: boolean
  form: FormSections
}) {
  const note = (
    <p id="dda-identity-note">
      {app.data_identity === 'viewer' ? IDENTITY_NOTE_VIEWER : identityNoteOwner(app.owner_email)}
    </p>
  )
  if (!canEdit) return note
  return (
    <>
      {note}
      <IdentityForm
        api={api}
        app={app}
        form={form}
        intro={<p>Decides whose data grants the app reads Agnes data with. Pick one, then save.</p>}
      />
    </>
  )
}

function IdentityForm({
  api,
  app,
  form,
  intro,
}: {
  api: ApiClient
  app: DataAppDetail
  form: FormSections
  intro: ReactNode
}) {
  const client = useMemo(() => dataAppDetailApi(api), [api])
  const queryClient = useQueryClient()
  const [confirmation, setConfirmation] = useState<{
    hint: string
    resolve: (confirmed: boolean) => void
  } | null>(null)
  const [generation, setGeneration] = useState(0)

  const patch = useMutation({
    mutationFn: (vars: { identity: 'owner' | 'viewer'; confirmBroadShare: boolean }) =>
      client.patch(app.slug, {
        data_identity: vars.identity,
        confirm_broad_share: vars.confirmBroadShare,
      }),
    onSuccess: (patched: DataAppPatchResult) => {
      const redeploy = (patched.redeploy ?? {}) as {
        triggered?: boolean
        ok?: boolean
        detail?: string
      }
      if (!redeploy.triggered) {
        toast('Saved. No redeploy was needed.', 'success')
      } else if (redeploy.ok) {
        toast('Saved — redeploy triggered.', 'success')
      } else {
        toast(
          'Saved, but the redeploy failed' + (redeploy.detail ? ': ' + redeploy.detail : '.'),
          'error',
        )
      }
      void queryClient.invalidateQueries({ queryKey: DETAIL_QUERY_KEY(app.slug) })
    },
  })

  const save = async (identity: 'owner' | 'viewer') => {
    try {
      await patch.mutateAsync({ identity, confirmBroadShare: false })
    } catch (error) {
      const needed = asBroadShareConfirmation(error)
      if (!needed) {
        if (error instanceof ApiError && error.status === 501) {
          throw new Error('Requires the Postgres app-state backend.', { cause: error })
        }
        throw error
      }
      const confirmed = await new Promise<boolean>((resolve) =>
        setConfirmation({ hint: needed.hint, resolve }),
      )
      if (!confirmed) {
        setConfirmation(null)
        setGeneration((g) => g + 1)
        throw new Error('Not saved: the change was not confirmed.', { cause: error })
      }
      try {
        await patch.mutateAsync({ identity, confirmBroadShare: true })
      } finally {
        setConfirmation(null)
      }
    }
  }

  return (
    <>
      {form.body(
        {
          id: 'identity',
          title: 'Data identity',
          intro,
          fields: [
            {
              kind: 'select',
              name: 'data_identity',
              label: 'Data identity',
              required: true,
              options: IDENTITY_OPTIONS,
            },
          ],
          values: { data_identity: app.data_identity },
          submitDisabled: patch.isPending,
          onSubmit: (values) => save(values.data_identity === 'viewer' ? 'viewer' : 'owner'),
        },
        `${app.slug}:${generation}`,
      )}
      <ConfirmAction
        open={confirmation !== null}
        title="This change needs confirmation"
        body={confirmation?.hint}
        confirmLabel="Proceed anyway"
        busy={patch.isPending}
        tone="danger"
        onCancel={() => confirmation?.resolve(false)}
        onConfirm={() => confirmation?.resolve(true)}
      />
    </>
  )
}

function ReadinessSection({ api, app }: { api: ApiClient; app: DataAppDetail }) {
  const client = useMemo(() => dataAppDetailApi(api), [api])
  const [shown, setShown] = useState(false)
  const readiness = useQuery({
    queryKey: READINESS_QUERY_KEY(app.slug),
    queryFn: () => client.readiness(app.slug),
    enabled: shown,
  })
  return (
    <div className="tw:flex tw:items-center tw:gap-2">
      {shown && readiness.data && (
        <Badge variant="pill" color={readiness.data.ready ? 'green-inverse' : 'gray-inverse'}>
          {readiness.data.ready ? 'ready' : 'not ready'}
        </Badge>
      )}
      <Button
        type="button"
        variant="secondary"
        size="small"
        onClick={() => {
          setShown(true)
          void readiness.refetch()
        }}
      >
        Check readiness
      </Button>
    </div>
  )
}

function LogsSection({ api, slug }: { api: ApiClient; slug: string }) {
  const client = useMemo(() => dataAppDetailApi(api), [api])
  const logs = useQuery({
    queryKey: LOGS_QUERY_KEY(slug),
    queryFn: () => client.logs(slug, 200),
    retry: false,
  })
  if (logs.isPending) return <StateView state="loading" message="Loading logs…" />
  let text: string
  if (logs.isError) text = 'Failed to load logs: ' + errMessage(logs.error)
  else text = logs.data.logs || '(no logs yet)'
  return <CodeBlock code={text} label="Logs" />
}

function DescriptionOverrideSection({
  api,
  app,
  form,
}: {
  api: ApiClient
  app: DataAppDetail
  form: FormSections
}) {
  const client = useMemo(() => dataAppDetailApi(api), [api])
  const queryClient = useQueryClient()

  return form.body(
    {
      id: 'description-override',
      title: 'Description override',
      intro: (
        <p>
          The ingest sync refreshes this app&apos;s description; a value here pins your own and
          won&apos;t be clobbered.
        </p>
      ),
      fields: [
        {
          kind: 'text',
          name: 'description',
          label: 'Description override',
          placeholder: 'Custom description…',
        },
      ],
      values: { description: app.description_override ?? '' },
      onSubmit: async (values) => {
        const description = typeof values.description === 'string' ? values.description : ''
        await client.patch(app.slug, { description, confirm_broad_share: false })
        toast('Saved', 'success')
        await queryClient.invalidateQueries({ queryKey: DETAIL_QUERY_KEY(app.slug) })
      },
    },
    app.slug,
  )
}

function sizeReadout(app: DataAppDetail): string {
  const option = SIZE_OPTIONS.find((o) => o.value === app.size)
  if (option) return option.label
  if (app.resources) {
    const cpus = app.resources.cpus ?? undefined
    const noun = cpus !== undefined && cpus <= 1 ? 'CPU' : 'CPUs'
    return `Custom — ${app.resources.memory} memory${cpus !== undefined ? `, ${cpus} ${noun}` : ''}`
  }
  return '—'
}

function EnvVarsEditor({ rows, onChange }: { rows: EnvRow[]; onChange: (rows: EnvRow[]) => void }) {
  return (
    <div className="tw:flex tw:flex-col tw:gap-3" role="group" aria-label="Environment variables">
      <div>
        <Label>Environment variables</Label>
        <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
          Stored in clear and visible to the app&apos;s owner and admins. Use the Secrets tab for
          credentials. Names starting with <code>AGNES_</code> are reserved.
        </p>
      </div>
      {rows.length === 0 && (
        <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">No environment variables set.</p>
      )}
      {rows.map((row, index) => (
        <div key={index} className="tw:flex tw:flex-wrap tw:items-end tw:gap-3">
          <TextInput
            aria-label="Variable name"
            value={row.name}
            onValueChange={(name) =>
              onChange(rows.map((r, i) => (i === index ? { ...r, name } : r)))
            }
            placeholder="NAME"
          />
          <TextInput
            aria-label={`Value of ${row.name || 'new variable'}`}
            value={row.value}
            onValueChange={(value) =>
              onChange(rows.map((r, i) => (i === index ? { ...r, value } : r)))
            }
          />
          <Button
            type="button"
            variant="secondary"
            size="small"
            aria-label={`Remove ${row.name || 'variable'}`}
            onClick={() => onChange(rows.filter((_, i) => i !== index))}
          >
            Remove
          </Button>
        </div>
      ))}
      <div>
        <Button
          type="button"
          variant="secondary"
          onClick={() => onChange([...rows, { name: '', value: '' }])}
        >
          Add variable
        </Button>
      </div>
    </div>
  )
}

function SettingsSection({
  api,
  app,
  isAdmin,
  form,
}: {
  api: ApiClient
  app: DataAppDetail
  isAdmin: boolean
  form: FormSections
}) {
  const client = useMemo(() => dataAppDetailApi(api), [api])
  const queryClient = useQueryClient()
  const [envRows, setEnvRows] = useState<EnvRow[]>(() => parseEnv(app.env))
  const initialEnvNames = useMemo(
    () => new Set(parseEnv(app.env).map((row) => row.name)),
    [app.env],
  )

  return (
    <>
      {form.body(
        {
          id: 'settings',
          title: 'Runtime settings',
          submitLabel: 'Save settings',
          intro: (
            <p>
              Idle timeout and sleep mode apply live. Size and environment variables are baked into
              the container, so they take effect after a redeploy.
            </p>
          ),
          fields: [
            {
              kind: 'number',
              name: 'idle_timeout_s',
              label: 'Idle timeout (seconds)',
              min: 0,
              help: `Between ${IDLE_TIMEOUT_MIN} and ${IDLE_TIMEOUT_MAX}. After this long without a request the app goes to sleep.`,
            },
            {
              kind: 'select',
              name: 'sleep_mode',
              label: 'Sleep mode',
              required: true,
              options: SLEEP_MODE_OPTIONS,
              help: SLEEP_MODE_HELP,
            },
            isAdmin
              ? {
                  kind: 'select',
                  name: 'size',
                  label: 'Size',
                  options: SIZE_OPTIONS,
                  help: 'How much memory and CPU the container gets. Takes effect after a redeploy.',
                }
              : {
                  kind: 'readonly',
                  name: 'size',
                  label: 'Size',
                  value: sizeReadout(app),
                },
          ],
          values: {
            idle_timeout_s: app.idle_timeout_s ?? 1800,
            sleep_mode: app.sleep_mode ?? 'recreate',
            size: app.size ?? '',
          },
          onSubmit: async (values) => {
            const env: Record<string, string> = {}
            const names = new Set<string>()
            for (const row of envRows) {
              if (!row.name) continue
              env[row.name] = row.value
              names.add(row.name)
            }
            const unsetEnv = [...initialEnvNames].filter((name) => !names.has(name))
            await client.patch(app.slug, {
              idle_timeout_s:
                typeof values.idle_timeout_s === 'number' ? values.idle_timeout_s : 1800,
              sleep_mode: values.sleep_mode === 'pause' ? 'pause' : 'recreate',
              ...(isAdmin && values.size ? { size: values.size as string } : {}),
              env,
              ...(unsetEnv.length ? { unset_env: unsetEnv } : {}),
              confirm_broad_share: false,
            })
            toast('Settings saved', 'success')
            await queryClient.invalidateQueries({ queryKey: DETAIL_QUERY_KEY(app.slug) })
          },
        },
        app.slug,
      )}
      <EnvVarsEditor rows={envRows} onChange={setEnvRows} />
    </>
  )
}

function DescriptionSection({
  api,
  app,
  form,
}: {
  api: ApiClient
  app: DataAppDetail
  form: FormSections
}) {
  const client = useMemo(() => dataAppDetailApi(api), [api])
  const queryClient = useQueryClient()

  return form.body(
    {
      id: 'app-description',
      title: 'Description',
      intro: <p>The one-line summary readers see in the library and on this page.</p>,
      fields: [
        {
          kind: 'text',
          name: 'app_description',
          label: 'Description',
          placeholder: 'Custom description…',
        },
      ],
      values: { app_description: app.description_override ?? app.description ?? '' },
      onSubmit: async (values) => {
        const description = typeof values.app_description === 'string' ? values.app_description : ''
        await client.patch(app.slug, { description, confirm_broad_share: false })
        toast('Saved', 'success')
        await queryClient.invalidateQueries({ queryKey: DETAIL_QUERY_KEY(app.slug) })
      },
    },
    app.slug,
  )
}

function SecretsSection({ api, app }: { api: ApiClient; app: DataAppDetail }) {
  const client = useMemo(() => dataAppDetailApi(api), [api])
  const queryClient = useQueryClient()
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
          variant="secondary"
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

function DeploymentDetailDialog({
  api,
  slug,
  deploymentId,
  onClose,
}: {
  api: ApiClient
  slug: string
  deploymentId: string
  onClose: () => void
}) {
  const client = useMemo(() => dataAppDetailApi(api), [api])
  const detail = useQuery({
    queryKey: DEPLOYMENT_DETAIL_QUERY_KEY(slug, deploymentId),
    queryFn: () => client.deploymentDetail(slug, deploymentId),
  })

  return (
    <ResultDialog title="Deployment details" onClose={onClose}>
      {detail.isPending ? (
        <StateView state="loading" message="Loading deployment…" />
      ) : detail.isError ? (
        <StateView state="failed" message={errMessage(detail.error)} />
      ) : (
        <DeploymentDetailBody detail={detail.data as DataAppDeploymentDetail} />
      )}
    </ResultDialog>
  )
}

function DeploymentDetailBody({ detail }: { detail: DataAppDeploymentDetail }) {
  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      <FactList
        facts={[
          { label: 'State', value: detail.state },
          { label: 'Approval', value: detail.approval_state },
          { label: 'Commit', value: detail.sha || '—' },
          { label: 'Trigger', value: detail.trigger },
          { label: 'Started', value: detail.started_at ?? '—' },
          { label: 'Finished', value: detail.finished_at ?? '—' },
          ...(detail.error ? [{ label: 'Error', value: detail.error }] : []),
        ]}
      />
      {detail.deploy_check && (
        <CodeBlock label="Deploy check" code={JSON.stringify(detail.deploy_check, null, 2)} />
      )}
      <CodeBlock label="Log tail" code={detail.log_tail || '(empty)'} />
    </div>
  )
}

function DeploymentsSection({ api, app }: { api: ApiClient; app: DataAppDetail }) {
  const client = useMemo(() => dataAppDetailApi(api), [api])
  const queryClient = useQueryClient()
  const [detailId, setDetailId] = useState<string | null>(null)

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

  const approve = useMutation({
    mutationFn: (deploymentId: string) => client.approveDeployment(app.slug, deploymentId),
    onSuccess: () => {
      toast('Approved for production', 'success')
      return queryClient.invalidateQueries({ queryKey: DEPLOYMENTS_QUERY_KEY(app.slug) })
    },
    onError: (e: unknown) => toast('Failed: ' + errMessage(e), 'error'),
  })

  const columns: Column<DataAppDeployment>[] = [
    { id: 'state', header: 'State', cell: (d) => d.state },
    { id: 'approval', header: 'Approval', cell: (d) => d.approval_state },
    { id: 'commit', header: 'Commit', cell: (d) => <code>{(d.sha || '—').slice(0, 12)}</code> },
    { id: 'trigger', header: 'Trigger', cell: (d) => d.trigger },
    { id: 'started', header: 'Started', cell: (d) => d.started_at ?? '—' },
    { id: 'finished', header: 'Finished', cell: (d) => d.finished_at ?? '—' },
    {
      id: 'actions',
      header: '',
      cell: (d) => {
        const deployed = d.state === 'succeeded' || d.state === 'superseded'
        return (
          <div className="tw:flex tw:gap-2">
            <Button
              type="button"
              variant="secondary"
              size="small"
              onClick={() => setDetailId(d.id)}
            >
              Details
            </Button>
            {deployed && d.approval_state !== 'final' && (
              <Button
                type="button"
                variant="secondary"
                size="small"
                disabled={approve.isPending}
                onClick={() => approve.mutate(d.id)}
              >
                Approve
              </Button>
            )}
            {!app.is_draft && deployed && d.approval_state === 'final' && (
              <Button
                type="button"
                variant="secondary"
                size="small"
                disabled={rollback.isPending}
                onClick={() => rollback.mutate(d.id)}
              >
                Roll back
              </Button>
            )}
          </div>
        )
      },
    },
  ]

  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        Newest first.{' '}
        {app.is_draft
          ? 'A draft records no commit, so there is nothing to roll back to.'
          : 'A succeeded deploy starts as a draft version — approve it to make it a rollback target.'}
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
      {detailId && (
        <DeploymentDetailDialog
          api={api}
          slug={app.slug}
          deploymentId={detailId}
          onClose={() => setDetailId(null)}
        />
      )}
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
    {
      id: 'columns',
      header: 'Columns',
      cell: (t) => (t.columns || []).map((c) => c.name).join(', '),
    },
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

function FileThumbnail({ file }: { file: DataAppFile }) {
  if (!isImageFile(file.path)) return <code>{file.path}</code>
  return (
    <span className="tw:flex tw:items-center tw:gap-2">
      <img src={file.url} alt={file.path} className="tw:size-8 tw:rounded tw:object-cover" />
      <code>{file.path}</code>
    </span>
  )
}

function bytesLabel(n: number): string {
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`
  return `${(n / (1024 * 1024)).toFixed(1)} MB`
}

export function FilesSection({ api, app }: { api: ApiClient; app: DataAppDetail }) {
  const client = useMemo(() => dataAppDetailApi(api), [api])
  const queryClient = useQueryClient()
  const [picked, setPicked] = useState<File | null>(null)
  const [destPath, setDestPath] = useState('')

  const list = useQuery({
    queryKey: FILES_QUERY_KEY(app.slug),
    queryFn: () => client.files(app.slug),
  })

  const invalidate = () => queryClient.invalidateQueries({ queryKey: FILES_QUERY_KEY(app.slug) })

  const upload = useMutation({
    mutationFn: ({ path, file }: { path: string; file: File }) =>
      client.putFile(app.slug, path, file),
    onSuccess: () => {
      setPicked(null)
      setDestPath('')
      toast('File uploaded', 'success')
      return invalidate()
    },
    onError: (e: unknown) => toast('Failed: ' + errMessage(e), 'error'),
  })

  const remove = useMutation({
    mutationFn: (path: string) => client.deleteFile(app.slug, path),
    onSuccess: () => {
      toast('File deleted', 'success')
      return invalidate()
    },
    onError: (e: unknown) => toast('Failed: ' + errMessage(e), 'error'),
  })

  const columns: Column<DataAppFile>[] = [
    { id: 'path', header: 'File', cell: (f) => <FileThumbnail file={f} /> },
    { id: 'size', header: 'Size', cell: (f) => bytesLabel(f.size_bytes) },
    { id: 'uploader', header: 'Uploaded by', cell: (f) => f.uploaded_by ?? '—' },
    { id: 'updated', header: 'Updated', cell: (f) => f.updated_at ?? '—' },
    {
      id: 'actions',
      header: '',
      cell: (f) => (
        <Button
          type="button"
          variant="secondary"
          size="small"
          disabled={remove.isPending}
          onClick={() => remove.mutate(f.path)}
        >
          Delete file
        </Button>
      ),
    },
  ]

  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        Files this app can read at runtime, served at{' '}
        <code>/apps/{app.slug}/_files/&lt;path&gt;</code>.
      </p>
      <IndexBody
        columns={columns}
        rows={list.data?.files ?? []}
        rowKey={(f) => f.path}
        state={list.isPending ? 'loading' : 'ready'}
        tableClassName="ds-table"
        messages={{ loading: 'Loading…', empty: 'No files yet.' }}
        view="table"
      />
      <form
        className="tw:flex tw:flex-wrap tw:items-end tw:gap-3"
        onSubmit={(e) => {
          e.preventDefault()
          const path = destPath.trim()
          if (picked && path) upload.mutate({ path, file: picked })
        }}
      >
        <div className="tw:flex tw:min-w-64 tw:flex-col tw:gap-1">
          <Label htmlFor="dda-file-picker">Upload a file</Label>
          <FileUpload
            maxFiles={1}
            multiple={false}
            onFilesChange={(files) => {
              const file = files[0] ?? null
              setPicked(file)
              setDestPath(file?.name ?? '')
            }}
          >
            <FileUpload.DropZone inputId="dda-file-picker" className="tw:py-4">
              Drop a file, or click to browse
            </FileUpload.DropZone>
            {picked && (
              <FileUpload.FileList
                files={[picked]}
                onRemove={() => {
                  setPicked(null)
                  setDestPath('')
                }}
              />
            )}
          </FileUpload>
        </div>
        {picked && (
          <div className="tw:flex tw:min-w-64 tw:flex-col tw:gap-1">
            <Label htmlFor="dda-file-path">Path</Label>
            <TextInput
              id="dda-file-path"
              value={destPath}
              onValueChange={setDestPath}
              placeholder="img/logo.png"
            />
          </div>
        )}
        <Button
          type="submit"
          variant="primary"
          disabled={upload.isPending || !picked || !destPath.trim()}
        >
          {upload.isPending ? 'Uploading…' : 'Upload'}
        </Button>
      </form>
    </div>
  )
}

function DeleteSection({ api, app }: { api: ApiClient; app: DataAppDetail }) {
  const client = useMemo(() => dataAppDetailApi(api), [api])
  const navigate = useNavigate()
  const [open, setOpen] = useState(false)
  const [typed, setTyped] = useState('')

  const remove = useMutation({
    mutationFn: () =>
      app.is_draft && app.parent_slug
        ? client.removeDraft(app.parent_slug, app.slug)
        : client.remove(app.slug),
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
  const sections: DetailSection[] = []
  if (app.kind === 'hosted') {
    sections.push({
      id: 'identity',
      title: 'Data identity',
      body: (
        <IdentitySection
          api={ctx.api}
          app={app}
          canEdit={ctx.canManage && !app.is_draft}
          form={ctx.form}
        />
      ),
    })
  }
  if (app.kind !== 'linked') {
    sections.push({
      id: 'readiness',
      title: 'Readiness',
      body: <ReadinessSection api={ctx.api} app={app} />,
    })
  }
  if (ctx.canManage && app.kind === 'hosted') {
    sections.push({
      id: 'settings',
      title: 'Runtime settings',
      body: <SettingsSection api={ctx.api} app={app} isAdmin={ctx.isAdmin} form={ctx.form} />,
    })
    sections.push({
      id: 'description',
      title: 'Description',
      body: <DescriptionSection api={ctx.api} app={app} form={ctx.form} />,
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
      id: 'files',
      title: 'Files',
      frame: false,
      body: <FilesSection api={ctx.api} app={app} />,
    })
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
      body: <DescriptionOverrideSection api={ctx.api} app={app} form={ctx.form} />,
    })
  }
  return sections
}

export function asideSections(app: DataAppDetail): DetailSection[] {
  return [factsSection(app)]
}
