import {
  Badge,
  Button,
  ButtonInline,
  Checkbox,
  ClipboardButton,
  FileUpload,
  Label,
  TextInput,
} from '@keboola/design'
import {
  Check,
  Trash2,
  Undo2,
  Database,
  FileText,
  History,
  KeyRound,
  Settings,
  Share2,
  ShieldCheck,
  Table,
  Terminal,
  Users,
} from '@keboola/design/icons'
import { useMemo, useState, type ReactNode } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { ApiClient } from '../../api/client'
import {
  CodeBlock,
  ConfirmAction,
  FactList,
  Timestamp,
  IndexBody,
  ResultDialog,
  StateView,
  type Column,
  type DetailSection,
  type Fact,
} from '../../patterns'
import { chatHref } from '../../patterns/PromptList'
import { toast } from '../../patterns/toast'
import type { FormSections, SelectOption } from '../../patterns/FormPage'
import { humanError } from '../../api/errorMessages'
import { asBroadShareConfirmation, dataAppDetailApi } from './api'
import { CompactDropZone } from './CompactDropZone'
import { FilesUnavailableNotice } from './FilesUnavailableNotice'
import { useFilesQuery } from './useFilesQuery'
import { sharingReadout } from './present'
import {
  DEPLOYMENT_DETAIL_QUERY_KEY,
  DEPLOYMENTS_QUERY_KEY,
  DETAIL_QUERY_KEY,
  LOGS_QUERY_KEY,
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

const IDLE_TIMEOUT_DEFAULT = 1800
const IDLE_TIMEOUT_PRESETS = [60, 300, 900, 1800, 3600, 7200, 21600, 43200, 86400, 172800]
const IDLE_TIMEOUT_MAX_MINUTES = 2880
const IDLE_TIMEOUT_CUSTOM = 'custom'

function formatIdleTimeout(seconds: number): string {
  if (seconds % 3600 === 0) {
    const hours = seconds / 3600
    return hours === 1 ? '1 hour' : `${hours} hours`
  }
  const minutes = seconds / 60
  return minutes === 1 ? '1 minute' : `${minutes} minutes`
}

const IDLE_TIMEOUT_OPTIONS: SelectOption[] = [
  ...IDLE_TIMEOUT_PRESETS.map((seconds) => ({
    value: String(seconds),
    label: formatIdleTimeout(seconds),
  })),
  { value: IDLE_TIMEOUT_CUSTOM, label: 'Custom…' },
]

function idleTimeoutChoice(seconds: number): string {
  return IDLE_TIMEOUT_PRESETS.includes(seconds) ? String(seconds) : IDLE_TIMEOUT_CUSTOM
}

function idleSecondsToSave(values: Record<string, unknown>, current: number): number {
  if (values.idle_timeout_choice !== IDLE_TIMEOUT_CUSTOM) {
    return Number(values.idle_timeout_choice) || IDLE_TIMEOUT_DEFAULT
  }
  const minutes = Number(values.idle_timeout_custom_minutes)
  if (!Number.isFinite(minutes) || minutes < 1) return current
  return minutes === Math.round(current / 60) ? current : Math.round(minutes) * 60
}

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
  return humanError(error)
}

function isImageFile(name: string): boolean {
  return /\.(png|jpe?g|gif|webp|svg|bmp)$/i.test(name)
}

interface SectionsContext {
  api: ApiClient
  canManage: boolean
  isAdmin: boolean
  form: FormSections
  canChat: boolean
  openShare?: () => void
}

interface AccessRow {
  id: string
  name: string
  access: string
}

function AccessSection({
  api,
  app,
  canManage,
  openShare,
}: {
  api: ApiClient
  app: DataAppDetail
  canManage: boolean
  openShare?: () => void
}) {
  const groups = useQuery({
    queryKey: ['data-app-access', 'groups'],
    queryFn: async () => {
      const { data, error } = await api.GET('/api/sharing/groups')
      if (error || !data) throw new Error('Could not load groups')
      return data as { id: string; name: string }[]
    },
  })
  const state = useQuery({
    queryKey: ['data-app-access', app.slug],
    queryFn: async () => {
      const { data, error } = await api.GET('/api/sharing/{resource_type}/{resource_id}', {
        params: { path: { resource_type: 'data_app', resource_id: app.slug } },
      })
      if (error || !data) throw new Error('Could not load sharing')
      return data as { group_ids?: string[] }
    },
  })
  const names = new Map((groups.data ?? []).map((g) => [g.id, g.name]))
  const rows: AccessRow[] = [
    { id: 'owner', name: app.owner_email, access: 'Owner · full control' },
    ...(state.data?.group_ids ?? []).map((id) => ({
      id,
      name: names.get(id) ?? id,
      access: 'Can open',
    })),
  ]
  const columns: Column<AccessRow>[] = [
    { id: 'who', header: 'Who', cell: (r) => r.name },
    { id: 'access', header: 'Access', cell: (r) => r.access },
  ]
  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      <IndexBody
        columns={columns}
        rows={rows}
        rowKey={(r) => r.id}
        state={state.isPending || groups.isPending ? 'loading' : 'ready'}
        tableClassName="ds-table"
        messages={{ loading: 'Loading…', empty: 'Not shared with anyone yet.' }}
        view="table"
      />
      {(state.data?.group_ids ?? []).length === 0 && (
        <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">Not shared with any group yet.</p>
      )}
      {canManage && openShare && (
        <div>
          <Button type="button" variant="secondary" onClick={openShare}>
            Change sharing
          </Button>
        </div>
      )}
    </div>
  )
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
    meta: { errorShownInline: true },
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
          disableSubmitUntilDirty: true,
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

const CHAT_LOG_CHARS = 3500

function logsChatPrompt(app: DataAppDetail, logs: string): string {
  const tail = logs.length > CHAT_LOG_CHARS ? logs.slice(-CHAT_LOG_CHARS) : logs
  return [
    `Help me debug my app "${app.name}" (slug ${app.slug}, state ${app.state}).`,
    app.state_detail ? `Last error: ${app.state_detail}` : '',
    `These are the latest log lines${logs.length > CHAT_LOG_CHARS ? ' (the end of the log)' : ''}:`,
    '',
    tail,
  ]
    .filter((line, index) => line !== '' || index === 4)
    .join('\n')
}

function LogsSection({
  api,
  app,
  canChat,
}: {
  api: ApiClient
  app: DataAppDetail
  canChat: boolean
}) {
  const client = useMemo(() => dataAppDetailApi(api), [api])
  const logs = useQuery({
    queryKey: LOGS_QUERY_KEY(app.slug),
    queryFn: () => client.logs(app.slug, 200),
    retry: false,
  })
  if (logs.isPending) return <StateView state="loading" message="Loading logs…" />
  const failed = logs.isError
  const text = failed
    ? 'Failed to load logs: ' + errMessage(logs.error)
    : logs.data.logs || '(no logs yet)'
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
      {!failed && logs.data.logs && (
        <div style={{ display: 'flex', gap: 8 }}>
          <ClipboardButton text={logs.data.logs} tooltip="Copied" variant="secondary" size="small">
            Copy logs
          </ClipboardButton>
          {canChat && (
            <Button asChild variant="secondary" size="small">
              <a href={chatHref(logsChatPrompt(app, logs.data.logs))}>Debug in chat</a>
            </Button>
          )}
        </div>
      )}
      <CodeBlock code={text} label="Logs" />
    </div>
  )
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
      disableSubmitUntilDirty: true,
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
  const currentIdleSeconds = app.idle_timeout_s ?? IDLE_TIMEOUT_DEFAULT

  return (
    <>
      {form.body(
        {
          id: 'settings',
          title: 'Runtime settings',
          submitLabel: 'Save settings',
          disableSubmitUntilDirty: true,
          intro: (
            <p>
              The sleep time and sleep mode apply live. Size is baked into the container, so it
              takes effect after a redeploy.
            </p>
          ),
          fields: [
            {
              kind: 'select',
              name: 'idle_timeout_choice',
              label: 'Put the app to sleep after',
              required: true,
              options: IDLE_TIMEOUT_OPTIONS,
              help: 'How long the app can go without a visit before it is put to sleep to save resources. It starts again on the next visit, which takes a moment.',
            },
            {
              kind: 'number',
              name: 'idle_timeout_custom_minutes',
              label: 'Custom time (minutes)',
              required: true,
              min: 1,
              max: IDLE_TIMEOUT_MAX_MINUTES,
              help: 'Between 1 minute and 48 hours (2880 minutes).',
              visibleWhen: (values) => values.idle_timeout_choice === IDLE_TIMEOUT_CUSTOM,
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
            idle_timeout_choice: idleTimeoutChoice(currentIdleSeconds),
            idle_timeout_custom_minutes: Math.max(1, Math.round(currentIdleSeconds / 60)),
            sleep_mode: app.sleep_mode ?? 'recreate',
            size: app.size ?? '',
          },
          onSubmit: async (values) => {
            await client.patch(app.slug, {
              idle_timeout_s: idleSecondsToSave(values, currentIdleSeconds),
              sleep_mode: values.sleep_mode === 'pause' ? 'pause' : 'recreate',
              ...(isAdmin && values.size ? { size: values.size as string } : {}),
              confirm_broad_share: false,
            })
            toast('Settings saved', 'success')
            await queryClient.invalidateQueries({ queryKey: DETAIL_QUERY_KEY(app.slug) })
          },
        },
        app.slug,
      )}
    </>
  )
}

interface EnvironmentRow {
  name: string
  value: string | null
  secret: boolean
  updated: string | null | undefined
}

function EnvironmentSection({ api, app }: { api: ApiClient; app: DataAppDetail }) {
  const client = useMemo(() => dataAppDetailApi(api), [api])
  const queryClient = useQueryClient()
  const [name, setName] = useState('')
  const [value, setValue] = useState('')
  const [secret, setSecret] = useState(false)
  const [removing, setRemoving] = useState<EnvironmentRow | null>(null)

  const secrets = useQuery({
    queryKey: SECRETS_QUERY_KEY(app.slug),
    queryFn: () => client.secrets(app.slug),
  })
  const rows: EnvironmentRow[] = [
    ...parseEnv(app.env).map((v) => ({
      name: v.name,
      value: v.value,
      secret: false,
      updated: null,
    })),
    ...(secrets.data?.secrets ?? []).map((sec) => ({
      name: sec.name,
      value: null,
      secret: true,
      updated: sec.updated_at,
    })),
  ].sort((a, b) => a.name.localeCompare(b.name))

  const refresh = () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: SECRETS_QUERY_KEY(app.slug) }),
      queryClient.invalidateQueries({ queryKey: DETAIL_QUERY_KEY(app.slug) }),
    ])

  const save = useMutation({
    mutationFn: async () => {
      if (secret) await client.setSecret(app.slug, name, value)
      else {
        await client.patch(app.slug, { env: { [name]: value }, confirm_broad_share: false })
      }
    },
    onSuccess: () => {
      toast(secret ? 'Secret saved' : 'Variable saved', 'success')
      setName('')
      setValue('')
      return refresh()
    },
    onError: (e: unknown) => toast.error(errMessage(e)),
  })

  const remove = useMutation({
    mutationFn: async (row: EnvironmentRow) => {
      if (row.secret) await client.unsetSecret(app.slug, row.name)
      else await client.patch(app.slug, { unset_env: [row.name], confirm_broad_share: false })
    },
    onSuccess: (_result, row) => {
      toast(row.secret ? 'Secret removed' : 'Variable removed', 'success')
      return refresh()
    },
    onError: (e: unknown) => toast.error(errMessage(e)),
  })

  const columns: Column<EnvironmentRow>[] = [
    { id: 'name', header: 'Name', cell: (r) => <code>{r.name}</code> },
    {
      id: 'value',
      header: 'Value',
      cell: (r) =>
        r.secret ? (
          <span className="tw:text-muted-foreground">•••••••• write-only</span>
        ) : (
          <code>{r.value}</code>
        ),
    },
    {
      id: 'kind',
      header: 'Type',
      cell: (r) =>
        r.secret ? (
          <Badge color="amber-inverse">Secret</Badge>
        ) : (
          <Badge color="gray-inverse">Variable</Badge>
        ),
    },
    { id: 'updated', header: 'Updated', cell: (r) => <Timestamp value={r.updated} /> },
    {
      id: 'actions',
      header: '',
      cell: (r) => (
        <Button
          type="button"
          variant="secondary"
          size="small"
          disabled={remove.isPending}
          aria-label={`Remove ${r.secret ? 'secret' : 'variable'} ${r.name}`}
          title="Remove"
          onClick={() => setRemoving(r)}
        >
          <Trash2 aria-hidden size={14} />
        </Button>
      ),
    },
  ]

  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        Both reach the app as environment variables after its next deploy. A variable is stored in
        clear and visible to the owner and admins; a secret is encrypted and never shown again.
        Names starting with <code>AGNES_</code> are reserved.
      </p>
      <IndexBody
        columns={columns}
        rows={rows}
        rowKey={(r) => `${r.secret ? 's' : 'v'}:${r.name}`}
        state={secrets.isPending ? 'loading' : rows.length === 0 ? 'empty' : 'ready'}
        tableClassName="ds-table"
        messages={{ loading: 'Loading…', empty: 'No variables or secrets yet. Add one below.' }}
        view="table"
      />
      <form
        className="tw:flex tw:flex-wrap tw:items-end tw:gap-3"
        onSubmit={(e) => {
          e.preventDefault()
          save.mutate()
        }}
      >
        <div className="tw:flex tw:min-w-48 tw:flex-1 tw:flex-col tw:gap-1">
          <Label htmlFor="dda-env-name">Name</Label>
          <TextInput id="dda-env-name" value={name} onValueChange={setName} placeholder="API_KEY" />
        </div>
        <div className="tw:flex tw:min-w-48 tw:flex-1 tw:flex-col tw:gap-1">
          <Label htmlFor="dda-env-value">Value</Label>
          <TextInput
            id="dda-env-value"
            type={secret ? 'password' : 'text'}
            value={value}
            onValueChange={setValue}
          />
        </div>
        <div className="tw:flex tw:items-center tw:gap-2 tw:pb-2">
          <Checkbox
            id="dda-env-secret"
            checked={secret}
            onCheckedChange={(checked) => setSecret(checked === true)}
          />
          <Label htmlFor="dda-env-secret">Secret</Label>
        </div>
        <Button
          type="submit"
          variant={save.isPending || !name || !value ? 'secondary' : 'primary'}
          disabled={save.isPending || !name || !value}
        >
          {secret ? 'Save secret' : 'Save variable'}
        </Button>
      </form>
      <ConfirmAction
        open={removing !== null}
        title={`Remove ${removing?.secret ? 'secret' : 'variable'} ${removing?.name ?? ''}?`}
        body="The app stops receiving it after its next deploy. This cannot be undone."
        confirmLabel="Remove"
        busyLabel="Removing…"
        busy={remove.isPending}
        tone="danger"
        onCancel={() => setRemoving(null)}
        onConfirm={() => {
          if (removing) remove.mutate(removing)
          setRemoving(null)
        }}
      />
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
    onError: (e: unknown) => toast.error(errMessage(e)),
  })

  const approve = useMutation({
    mutationFn: (deploymentId: string) => client.approveDeployment(app.slug, deploymentId),
    onSuccess: () => {
      toast('Approved for production', 'success')
      return queryClient.invalidateQueries({ queryKey: DEPLOYMENTS_QUERY_KEY(app.slug) })
    },
    onError: (e: unknown) => toast.error(errMessage(e)),
  })

  const columns: Column<DataAppDeployment>[] = [
    {
      id: 'state',
      header: 'State',
      cell: (d) =>
        d.state === 'succeeded' || d.state === 'superseded'
          ? `${d.state} · ${d.approval_state === 'final' ? 'approved' : 'draft'}`
          : d.state,
    },
    { id: 'commit', header: 'Commit', cell: (d) => <code>{(d.sha || '—').slice(0, 12)}</code> },
    { id: 'trigger', header: 'Trigger', cell: (d) => d.trigger },
    { id: 'started', header: 'Started', cell: (d) => <Timestamp value={d.started_at} /> },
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
                aria-label="Approve for rollback"
                title="Approve"
                onClick={() => approve.mutate(d.id)}
              >
                <Check aria-hidden size={14} />
              </Button>
            )}
            {!app.is_draft && deployed && d.approval_state === 'final' && (
              <Button
                type="button"
                variant="secondary"
                size="small"
                disabled={rollback.isPending}
                aria-label="Roll back to this deployment"
                title="Roll back"
                onClick={() => rollback.mutate(d.id)}
              >
                <Undo2 aria-hidden size={14} />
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

  const { query: list, unavailableReason } = useFilesQuery(api, app.slug)
  const unavailable = unavailableReason !== null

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
    onError: (e: unknown) => toast.error(errMessage(e)),
  })

  const remove = useMutation({
    mutationFn: (path: string) => client.deleteFile(app.slug, path),
    onSuccess: () => {
      toast('File deleted', 'success')
      return invalidate()
    },
    onError: (e: unknown) => toast.error(errMessage(e)),
  })

  const columns: Column<DataAppFile>[] = [
    { id: 'path', header: 'File', cell: (f) => <FileThumbnail file={f} /> },
    { id: 'size', header: 'Size', cell: (f) => bytesLabel(f.size_bytes) },
    { id: 'uploader', header: 'Uploaded by', cell: (f) => f.uploaded_by ?? '—' },
    { id: 'updated', header: 'Updated', cell: (f) => <Timestamp value={f.updated_at} /> },
    {
      id: 'actions',
      header: '',
      cell: (f) => (
        <Button
          type="button"
          variant="secondary"
          size="small"
          disabled={remove.isPending}
          aria-label={`Delete file ${f.path}`}
          title="Delete file"
          onClick={() => remove.mutate(f.path)}
        >
          <Trash2 aria-hidden size={14} />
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
      {unavailable ? (
        <FilesUnavailableNotice reason={unavailableReason ?? ''} />
      ) : (
        <IndexBody
          columns={columns}
          rows={list.data?.files ?? []}
          rowKey={(f) => f.path}
          state={list.isPending ? 'loading' : 'ready'}
          tableClassName="ds-table"
          messages={{ loading: 'Loading…', empty: 'No files yet.' }}
          view="table"
        />
      )}
      {!unavailable && (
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
              <CompactDropZone inputId="dda-file-picker" />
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
      )}
    </div>
  )
}

interface AsideContext {
  canManage: boolean
  isAdmin: boolean
  isOwner: boolean
  instanceName: string
  openShare?: () => void
}

function Block({ title, icon, children }: { title: string; icon: ReactNode; children: ReactNode }) {
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
      <span
        style={{
          fontSize: 11,
          fontWeight: 600,
          letterSpacing: '0.06em',
          textTransform: 'uppercase',
          color: 'var(--ds-text-muted)',
          display: 'inline-flex',
          alignItems: 'center',
          gap: 6,
        }}
      >
        {icon}
        {title}
      </span>
      {children}
    </div>
  )
}

function reachText(app: DataAppDetail, instanceName: string): string {
  if (app.visibility === 'workspace') return `Everyone signed in to ${instanceName}`
  if (app.visibility === 'shared') return 'Specific groups'
  return 'Only the owner'
}

function checkOf(app: DataAppDetail): { tone: 'warn' | 'neutral'; text: string } {
  if (app.kind === 'linked')
    return { tone: 'neutral', text: 'OK — it runs elsewhere; nothing to check here.' }
  if (app.state === 'running') return { tone: 'neutral', text: 'OK — the app is running.' }
  if (app.state === 'error')
    return { tone: 'warn', text: app.state_detail || 'The last deploy failed.' }
  if (app.state === 'sleeping')
    return { tone: 'neutral', text: 'OK — asleep; it wakes on the next visit.' }
  if (app.state === 'deploying') return { tone: 'neutral', text: 'Deploying now.' }
  return { tone: 'neutral', text: 'Not running yet — deploy it to open it.' }
}

function WhoSeesWhat({ app, ctx }: { app: DataAppDetail; ctx: AsideContext }) {
  const hosted = app.kind === 'hosted'
  const check = checkOf(app)
  const role = ctx.isOwner ? 'Owner' : ctx.isAdmin ? 'Admin' : 'Viewer'
  const facts: Fact[] = [
    { label: 'Status', value: app.state_label },
    { label: 'Reach', value: sharingReadout(app) },
  ]
  if (hosted) {
    facts.push({
      label: 'Head',
      value: <code>{(app.deployed_sha || '—').slice(0, 7)}</code>,
    })
  }
  facts.push(
    { label: 'Your role', value: role },
    { label: 'Updated', value: <Timestamp value={app.updated_at} /> },
    { label: 'Owner', value: app.owner_email },
  )
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 18 }}>
      <Block title="Who can open it" icon={<Users aria-hidden size={14} />}>
        <strong style={{ fontSize: 14 }}>{reachText(app, ctx.instanceName)}</strong>
        <span style={{ fontSize: 14 }}>{app.owner_email} owns it.</span>
        {ctx.canManage && ctx.openShare && (
          <span>
            <ButtonInline type="button" onClick={ctx.openShare}>
              Change sharing
            </ButtonInline>
          </span>
        )}
      </Block>
      {hosted && (
        <Block title="Data" icon={<Database aria-hidden size={14} />}>
          <strong style={{ fontSize: 14 }}>
            {app.data_identity === 'viewer' ? "Each viewer's own grants" : "The owner's grants"}
          </strong>
          {ctx.canManage && (
            <span>
              <a href="#identity">Change data</a>
            </span>
          )}
        </Block>
      )}
      <Block title="Check" icon={<ShieldCheck aria-hidden size={14} />}>
        <div
          style={{
            padding: '8px 12px',
            borderRadius: 'var(--ds-radius-md)',
            fontSize: 14,
            ...(check.tone === 'warn'
              ? {
                  background: 'var(--ds-warn-bg)',
                  color: 'var(--ds-warn-ink)',
                }
              : {
                  background: 'var(--ds-accent-success-bg)',
                  color: 'var(--ds-accent-success-ink)',
                }),
          }}
        >
          {check.text}
        </div>
      </Block>
      <FactList facts={facts} />
      {ctx.canManage && app.visibility === 'private' && (
        <span style={{ fontSize: 13, color: 'var(--ds-text-muted)' }}>
          Not shared with any group yet — see <a href="#access">People &amp; access</a>.
        </span>
      )}
    </div>
  )
}

export function asideSections(app: DataAppDetail, ctx: AsideContext): DetailSection[] {
  return [
    {
      id: 'who-sees',
      icon: <Share2 aria-hidden size={16} />,
      title: 'Who sees what',
      frame: true,
      body: <WhoSeesWhat app={app} ctx={ctx} />,
    },
  ]
}

export function mainSections(app: DataAppDetail, ctx: SectionsContext): DetailSection[] {
  const sections: DetailSection[] = []
  if (app.kind === 'hosted' && ctx.canManage) {
    sections.push({
      id: 'access',
      icon: <Users aria-hidden size={16} />,
      title: 'People & access',
      meta: 'Who can open it and who can change sharing',
      collapsible: 'closed',
      body: (
        <AccessSection
          api={ctx.api}
          app={app}
          canManage={ctx.canManage}
          openShare={ctx.openShare}
        />
      ),
    })
  }
  if (app.kind === 'hosted') {
    sections.push({
      id: 'identity',
      icon: <Database aria-hidden size={16} />,
      title: 'Data identity',
      meta: 'Whose data the app shows its viewers',
      collapsible: 'closed',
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
  if (ctx.canManage && app.kind === 'hosted') {
    sections.push({
      id: 'settings',
      icon: <Settings aria-hidden size={16} />,
      title: 'Runtime settings',
      meta: 'Sleep time, size and environment variables',
      collapsible: 'closed',
      body: <SettingsSection api={ctx.api} app={app} isAdmin={ctx.isAdmin} form={ctx.form} />,
    })
    if (!app.is_draft) {
      sections.push({
        id: 'environment',
        icon: <KeyRound aria-hidden size={16} />,
        title: 'Variables & secrets',
        meta: 'Values the app reads; secrets are encrypted and write-only',
        collapsible: 'closed',
        body: <EnvironmentSection api={ctx.api} app={app} />,
      })
    }
    sections.push({
      id: 'deployments',
      icon: <History aria-hidden size={16} />,
      title: 'Deployments',
      meta: 'Versions: approve one, or roll back to it',
      collapsible: 'closed',
      body: <DeploymentsSection api={ctx.api} app={app} />,
    })
    if (!app.is_draft) {
      sections.push({
        id: 'data-tables',
        icon: <Table aria-hidden size={16} />,
        title: 'App-owned tables',
        meta: 'Tables the app writes its own data to',
        collapsible: 'closed',
        body: <DataTablesSection api={ctx.api} app={app} />,
      })
    }
    sections.push({
      id: 'files',
      icon: <FileText aria-hidden size={16} />,
      title: 'Files',
      meta: 'Uploads the app can read at runtime',
      collapsible: 'closed',
      body: <FilesSection api={ctx.api} app={app} />,
    })
    sections.push({
      id: 'logs',
      icon: <Terminal aria-hidden size={16} />,
      title: 'Logs',
      meta: 'What the app prints while it runs',
      collapsible: 'closed',
      body: <LogsSection api={ctx.api} app={app} canChat={ctx.canChat} />,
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
