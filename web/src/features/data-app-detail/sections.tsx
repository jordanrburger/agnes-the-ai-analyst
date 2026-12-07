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
  Trash2,
  BarChart3,
  Bell,
  Bot,
  Code,
  Coins,
  Database,
  FileText,
  History,
  KeyRound,
  PanelLeft,
  Settings,
  Share2,
  ShieldCheck,
  Table,
  Terminal,
  Timer,
  Users,
} from '@keboola/design/icons'
import { CopyFromLiveNote } from '../data-app-code/CopyFromLiveDialog'
import { AppMenuSettings } from '../app-menu/AppMenuSettings'
import { useMemo, useState, type ReactNode } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { ApiClient } from '../../api/client'
import { Link } from '@tanstack/react-router'
import { useAppDetailPlace } from './paths'
import {
  AppLink,
  CodeBlock,
  ConfirmAction,
  FactList,
  Timestamp,
  IndexBody,
  IconButton,
  InfoTip,
  LoadFailed,
  StateView,
  type Column,
  type DetailSection,
  type Fact,
} from '../../patterns'
import { chatHref } from '../../patterns/PromptList'
import { toast } from '../../patterns/toast'
import { LeaveGuard } from '../../patterns/leaveGuard'
import type { FormSections, SelectOption } from '../../patterns/FormPage'
import { humanError } from '../../api/errorMessages'
import { asBroadShareConfirmation, dataAppDetailApi } from './api'
import { CompactDropZone } from './CompactDropZone'
import { DeploymentsSection } from './deployments'
import { JobsSection, jobRunLink } from './jobs'
import { PushAccessSection } from './pushAccess'
import { CodeSection } from '../data-app-code/CodeSection'
import {
  FILES_CACHE_CUSTOM,
  FILES_CACHE_OPTIONS,
  FILES_CACHE_TTL_MAX_SECONDS,
  FILES_CACHE_UNIT_OPTIONS,
  filesCacheChoice,
  filesCacheCustomDefaults,
  filesCacheSecondsToSave,
} from './cacheTtl'
import { FilesUnavailableNotice } from './FilesUnavailableNotice'
import { AlertsSection } from './AlertsSection'
import { LabelsSection } from './LabelsSection'
import { AppTransferControl } from '../ownership-transfer/AppTransferControl'
import { useFilesQuery } from './useFilesQuery'
import { QueryCostSection } from './queryCost'
import { UsageSection } from './usage'
import { AgentAccessBlock } from './AgentAccess'
import { IDENTITY_COPY, OWNER_SHARED_WARNING, identityKind } from './identityCopy'
import { CAN_SEE, ownerNameOf, readsAs, whatYouSee, whoCanOpen } from './accessWords'
import { collaboratorLabel, useCollaborators } from './collaborators'
import { DETAIL_QUERY_KEY, LOGS_QUERY_KEY, SECRETS_QUERY_KEY, FILES_QUERY_KEY } from './keys'
import {
  type DataAppDetail,
  type DataAppFile,
  type DataAppPatchResult,
  type DataAppTable,
} from './types'
import { pluralize } from '../../patterns/pluralize'
import { formatBytes } from '../../patterns/numberFormat'
import { parseEnv } from './env'
import { useSecretsQuery, useTablesQuery } from './queries'
import { sectionVisibility } from './sectionVisibility'
import {
  IDLE_TIMEOUT_DEFAULT,
  accessSummary,
  formatIdleTimeout,
  identitySummary,
} from './summaries'
import type { SectionSummaries } from './useSectionSummaries'
import { useBrand } from '../../brand'

const IDENTITY_OPTIONS: SelectOption[] = [
  {
    value: 'owner',
    label: IDENTITY_COPY.owner.label,
    hint: IDENTITY_COPY.owner.oneLiner,
  },
  {
    value: 'viewer',
    label: IDENTITY_COPY.viewer.label,
    hint: IDENTITY_COPY.viewer.oneLiner,
  },
]

const SLEEP_MODE_OPTIONS: SelectOption[] = [
  { value: 'recreate', label: 'Recreate' },
  { value: 'pause', label: 'Pause' },
]

const SLEEP_MODE_HELP =
  'Recreate removes the idle container and rebuilds it on the next request. Pause freezes it and resumes faster, but keeps its memory for a while.'

const STOP_PAUSED_PRESETS = [1800, 3600, 7200, 14400, 28800, 86400]
const STOP_PAUSED_DEFAULT = 14400
const STOP_PAUSED_INSTANCE = 'instance'
const STOP_PAUSED_NEVER = 'Never'

const SIZE_OPTIONS: SelectOption[] = [
  { value: 'xsmall', label: 'Xsmall — 512 MiB memory, 0.5 CPU' },
  { value: 'small', label: 'Small — 1 GiB memory, 1 CPU' },
  { value: 'medium', label: 'Medium — 2 GiB memory, 2 CPUs' },
  { value: 'large', label: 'Large — 4 GiB memory, 4 CPUs' },
]

const CRITICALITY_OPTIONS: SelectOption[] = [
  { value: '1', label: '1 — Business critical: keep it fast and up' },
  { value: '2', label: '2 — Important: grow it when it struggles repeatedly' },
  { value: '3', label: '3 — Everyday: grow it only when it keeps struggling' },
]

const IDLE_TIMEOUT_PRESETS = [60, 300, 900, 1800, 3600, 7200, 21600, 43200, 86400, 172800]
const IDLE_TIMEOUT_MAX_MINUTES = 2880
const IDLE_TIMEOUT_CUSTOM = 'custom'

const ADMIN_ONLY = 'Only an admin can set it'

function idleTimeoutOptions(ownerMaxSeconds: number | null, current: number): SelectOption[] {
  return [
    ...IDLE_TIMEOUT_PRESETS.map((seconds) => ({
      value: String(seconds),
      label: formatIdleTimeout(seconds),
      unavailable:
        ownerMaxSeconds !== null && seconds > ownerMaxSeconds && seconds !== current
          ? ADMIN_ONLY
          : null,
    })),
    { value: IDLE_TIMEOUT_CUSTOM, label: 'Custom…' },
  ]
}

function stopPausedLabel(seconds: number): string {
  return seconds === 0 ? STOP_PAUSED_NEVER : formatIdleTimeout(seconds)
}

function stopPausedOptions(
  instanceSeconds: number,
  ownerLimited: boolean,
  current: number | null,
): SelectOption[] {
  const presets =
    current && !STOP_PAUSED_PRESETS.includes(current)
      ? [...STOP_PAUSED_PRESETS, current].sort((a, b) => a - b)
      : STOP_PAUSED_PRESETS
  const adminOnly = (seconds: number) =>
    ownerLimited &&
    instanceSeconds !== 0 &&
    seconds !== current &&
    (seconds === 0 || seconds > instanceSeconds)
  return [
    {
      value: STOP_PAUSED_INSTANCE,
      label: `Instance setting (${stopPausedLabel(instanceSeconds).toLowerCase()})`,
    },
    ...[...presets, 0].map((seconds) => ({
      value: String(seconds),
      label: stopPausedLabel(seconds),
      unavailable: adminOnly(seconds) ? ADMIN_ONLY : null,
    })),
  ]
}

function stopPausedToSave(
  values: Record<string, unknown>,
  current: number | null,
): { stop_paused_after_s?: number | null } {
  const choice = values.stop_paused_after
  if (typeof choice !== 'string') return {}
  const next = choice === STOP_PAUSED_INSTANCE ? null : Number(choice)
  return next === current ? {} : { stop_paused_after_s: next }
}

function sleepModeOptions(pauseLocked: boolean): SelectOption[] {
  return SLEEP_MODE_OPTIONS.map((option) => ({
    ...option,
    unavailable: pauseLocked && option.value === 'pause' ? ADMIN_ONLY : null,
  }))
}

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

function identityNoteOwner(ownerEmail: string): string {
  return (
    "Viewers see data under the app owner's grants (" +
    ownerEmail +
    '). Sharing this app publishes what it fetches.'
  )
}
const IDENTITY_NOTE_VIEWER = 'Each viewer sees only what their own grants allow (admins included).'

function identityNoteServiceAccount(account: {
  id: string
  name?: string | null
  active: boolean
}): string {
  const name = account.name || account.id
  return account.active
    ? 'Viewers see data under the grants of the service account ' +
        name +
        '. Sharing this app publishes what it fetches.'
    : 'The service account ' +
        name +
        ' this app runs as is deactivated, so the app cannot read data. An admin turns the account back on or moves the app off it.'
}

const SERVICE_ACCOUNT_OPTION: SelectOption = {
  value: 'service_account',
  label: IDENTITY_COPY.service_account.label,
  hint: IDENTITY_COPY.service_account.oneLiner,
}

export function identityNote(app: DataAppDetail): string {
  if (app.service_account) return identityNoteServiceAccount(app.service_account)
  return app.data_identity === 'viewer' ? IDENTITY_NOTE_VIEWER : identityNoteOwner(app.owner_email)
}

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
  canBindServiceAccount: boolean
  form: FormSections
  canChat: boolean
  agentAccess: boolean
  openShare?: () => void
  codeSearch?: { file?: string; view?: string }
  codeOpen?: boolean | null
  onCodeOpenChange?: (open: boolean) => void
  summaries?: SectionSummaries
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
  const collaborators = useCollaborators(api, app.slug)
  const names = new Map((groups.data ?? []).map((g) => [g.id, g.name]))
  const rows: AccessRow[] = [
    { id: 'owner', name: app.owner_email, access: 'Owner · full control' },
    ...(collaborators.data?.collaborators ?? []).map((c) => ({
      id: `collaborator:${c.type}:${c.id}`,
      name: collaboratorLabel(c),
      access: 'Can edit',
    })),
    ...(state.data?.group_ids ?? []).map((id) => ({
      id,
      name: names.get(id) ?? id,
      access: CAN_SEE,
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
  isAdmin,
  canBindServiceAccount,
  form,
}: {
  api: ApiClient
  app: DataAppDetail
  canEdit: boolean
  isAdmin: boolean
  canBindServiceAccount: boolean
  form: FormSections
}) {
  const brand = useBrand()
  const note = (
    <p id="dda-identity-note">
      {app.service_account
        ? identityNoteServiceAccount(app.service_account)
        : app.data_identity === 'viewer'
          ? IDENTITY_NOTE_VIEWER
          : identityNoteOwner(app.owner_email)}
    </p>
  )
  if (!canEdit || (app.service_account && !isAdmin)) return <>{note}</>
  return (
    <>
      {note}
      <IdentityForm
        api={api}
        app={app}
        form={form}
        serviceAccounts={isAdmin && (canBindServiceAccount || app.service_account != null)}
        canBindServiceAccount={canBindServiceAccount}
        intro={
          <p>
            Decides whose data grants the app reads {brand.full} data with. Pick one, then save.
            {isAdmin &&
              (canBindServiceAccount || app.service_account != null) &&
              ' Binding the app to a service account, or moving it off one, redeploys it and revokes the tokens it held.'}
          </p>
        }
      />
    </>
  )
}

function useServiceAccountOptions(
  api: ApiClient,
  app: DataAppDetail,
  enabled: boolean,
  canBind: boolean,
): { options: SelectOption[]; problem: string | null } {
  const client = useMemo(() => dataAppDetailApi(api), [api])
  const accounts = useQuery({
    queryKey: ['admin-users', 'service-accounts'],
    queryFn: () => client.serviceAccounts(),
    enabled: enabled && canBind,
  })
  const bound = app.service_account
  const options: SelectOption[] = canBind
    ? (accounts.data ?? [])
        .filter((account) => account.active || account.id === bound?.id)
        .map((account) => ({ value: account.id, label: account.name || account.email }))
    : []
  if (bound && !options.some((option) => option.value === bound.id)) {
    options.unshift({ value: bound.id, label: bound.name || bound.id })
  }
  const problem = accounts.isError
    ? "Couldn't load the service accounts: " + humanError(accounts.error)
    : canBind && accounts.isSuccess && options.length === 0
      ? 'No active service account yet. Create one under People, then come back.'
      : null
  return { options, problem }
}

function IdentityForm({
  api,
  app,
  form,
  serviceAccounts,
  canBindServiceAccount,
  intro,
}: {
  api: ApiClient
  app: DataAppDetail
  form: FormSections
  serviceAccounts: boolean
  canBindServiceAccount: boolean
  intro: ReactNode
}) {
  const accounts = useServiceAccountOptions(api, app, serviceAccounts, canBindServiceAccount)
  const client = useMemo(() => dataAppDetailApi(api), [api])
  const queryClient = useQueryClient()
  const [confirmation, setConfirmation] = useState<{
    hint: string
    identity: string
    resolve: (confirmed: boolean) => void
  } | null>(null)
  const [generation, setGeneration] = useState(0)

  const patch = useMutation({
    meta: { errorShownInline: true },
    mutationFn: (vars: { identity: string; confirmBroadShare: boolean }) =>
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

  const save = async (identity: string) => {
    try {
      await patch.mutateAsync({ identity, confirmBroadShare: false })
    } catch (error) {
      const needed = asBroadShareConfirmation(error)
      if (!needed) {
        throw error
      }
      const confirmed = await new Promise<boolean>((resolve) =>
        setConfirmation({ hint: needed.hint, identity, resolve }),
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
          inlineSubmit: true,
          intro,
          fields: [
            {
              kind: 'select',
              name: 'data_identity',
              label: 'Data identity',
              required: true,
              options: serviceAccounts
                ? [...IDENTITY_OPTIONS, SERVICE_ACCOUNT_OPTION]
                : IDENTITY_OPTIONS,
              tooltip: (
                <>
                  <p>{IDENTITY_COPY.owner.long}</p>
                  <p>{IDENTITY_COPY.viewer.long}</p>
                  {serviceAccounts && <p>{IDENTITY_COPY.service_account.long}</p>}
                </>
              ),
              help: (values) => {
                if (values.data_identity === 'service_account')
                  return IDENTITY_COPY.service_account.long
                const viewer = values.data_identity === 'viewer'
                const copy = viewer ? IDENTITY_COPY.viewer : IDENTITY_COPY.owner
                return (
                  <>
                    {copy.long}
                    {!viewer && app.visibility !== 'private' && (
                      <strong className="tw:block">{OWNER_SHARED_WARNING}</strong>
                    )}
                  </>
                )
              },
            },
            {
              kind: 'select',
              name: 'service_account',
              label: 'Run as',
              required: true,
              options: accounts.options,
              visibleWhen: (values) => values.data_identity === 'service_account',
              help:
                accounts.problem ??
                (canBindServiceAccount
                  ? 'The service account the app reads data as.'
                  : 'Binding apps to service accounts is switched off; you can still move this app off its account.'),
            },
          ],
          values: {
            data_identity: app.data_identity,
            service_account: app.service_account?.id ?? '',
          },
          submitDisabled: patch.isPending,
          onSubmit: (values) =>
            save(
              values.data_identity === 'service_account'
                ? 'service_account:' + String(values.service_account)
                : values.data_identity === 'viewer'
                  ? 'viewer'
                  : 'owner',
            ),
        },
        `${app.slug}:${generation}`,
      )}
      <ConfirmAction
        open={confirmation !== null}
        title="This change needs confirmation"
        body={
          confirmation && (
            <>
              <p>{confirmation.hint}</p>
              {confirmation.identity === 'owner' && <p>{IDENTITY_COPY.owner.long}</p>}
            </>
          )
        }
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
  if (logs.isError) return <LoadFailed what="the logs" query={logs} />
  const text = logs.data.logs || '(no logs yet)'
  return (
    <div className="tw:flex tw:flex-col tw:gap-2.5">
      {logs.data.logs && (
        <div className="tw:flex tw:gap-2">
          <ClipboardButton text={logs.data.logs} tooltip="Copied" variant="secondary" size="small">
            Copy logs
          </ClipboardButton>
          {canChat && (
            <Button asChild variant="secondary" size="small">
              <AppLink href={chatHref(logsChatPrompt(app, logs.data.logs))}>Debug in chat</AppLink>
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
        toast('Description override saved.', 'success')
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
  const limits = isAdmin ? null : (app.sleep_limits ?? null)
  const ownerMaxSeconds = limits ? limits.max_idle_timeout_s : null
  const customMaxMinutes =
    ownerMaxSeconds === null
      ? IDLE_TIMEOUT_MAX_MINUTES
      : Math.max(Math.floor(ownerMaxSeconds / 60), Math.round(currentIdleSeconds / 60))
  const pauseLocked = !!limits && !limits.owner_pause_allowed && app.sleep_mode !== 'pause'
  const instanceStopPaused = app.sleep_limits?.stop_paused_after_s ?? STOP_PAUSED_DEFAULT
  const stopPausedPerApp = app.sleep_limits?.stop_paused_after_per_app ?? false
  const currentStopPaused = app.stop_paused_after_s ?? null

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
              The sleep settings apply live. Size is baked into the container, so it takes effect
              after a redeploy.
            </p>
          ),
          fields: [
            {
              kind: 'select',
              name: 'idle_timeout_choice',
              label: 'Put the app to sleep after',
              required: true,
              options: idleTimeoutOptions(ownerMaxSeconds, currentIdleSeconds),
              help: 'How long the app can go without a visit before it is put to sleep to save resources. It starts again on the next visit, which takes a moment.',
            },
            {
              kind: 'number',
              name: 'idle_timeout_custom_minutes',
              label: 'Custom time (minutes)',
              required: true,
              min: 1,
              max: customMaxMinutes,
              help:
                ownerMaxSeconds === null
                  ? 'Between 1 minute and 48 hours (2880 minutes).'
                  : `Up to ${pluralize(Math.floor(ownerMaxSeconds / 60), 'minute')}; the time the app has now stays until you change it. An admin can set a longer time.`,
              visibleWhen: (values) => values.idle_timeout_choice === IDLE_TIMEOUT_CUSTOM,
            },
            {
              kind: 'select',
              name: 'sleep_mode',
              label: 'Sleep mode',
              required: true,
              options: sleepModeOptions(pauseLocked),
              help: SLEEP_MODE_HELP,
            },
            stopPausedPerApp
              ? {
                  kind: 'select',
                  name: 'stop_paused_after',
                  label: 'Free its memory after',
                  required: true,
                  options: stopPausedOptions(instanceStopPaused, !!limits, currentStopPaused),
                  help: 'How long the app keeps its memory while paused. Then it is removed, and its next visit starts it again, as in Recreate. Never keeps it paused with its memory.',
                  visibleWhen: (values) => values.sleep_mode === 'pause',
                }
              : {
                  kind: 'readonly',
                  name: 'stop_paused_after',
                  label: 'Free its memory after',
                  value: `Instance setting (${stopPausedLabel(instanceStopPaused).toLowerCase()})`,
                  visibleWhen: (values) => values.sleep_mode === 'pause',
                },
            {
              kind: 'select',
              name: 'criticality',
              label: 'How critical is this app?',
              options: CRITICALITY_OPTIONS,
              help: 'When automatic scaling is on, a more critical app is moved to a faster backend sooner and may grow larger. Applies live.',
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
            stop_paused_after:
              currentStopPaused === null ? STOP_PAUSED_INSTANCE : String(currentStopPaused),
            criticality: String(app.criticality ?? 3),
            size: app.size ?? '',
          },
          onSubmit: async (values) => {
            await client.patch(app.slug, {
              idle_timeout_s: idleSecondsToSave(values, currentIdleSeconds),
              sleep_mode: values.sleep_mode === 'pause' ? 'pause' : 'recreate',
              ...(stopPausedPerApp ? stopPausedToSave(values, currentStopPaused) : {}),
              ...(Number(values.criticality) !== (app.criticality ?? 3)
                ? { criticality: Number(values.criticality) }
                : {}),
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

  const secrets = useSecretsQuery(api, app.slug)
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
        <IconButton
          variant="secondary"
          size="small"
          disabled={remove.isPending}
          label={`Remove ${r.secret ? 'secret' : 'variable'} ${r.name}`}
          onClick={() => setRemoving(r)}
        >
          <Trash2 aria-hidden size={14} />
        </IconButton>
      ),
    },
  ]

  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      <CopyFromLiveNote api={api} app={app} />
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
        <LeaveGuard dirty={name.trim() !== '' || value !== ''} />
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
          disabled={save.isPending}
          disabledReason={!name ? 'Enter a name.' : !value ? 'Enter a value.' : undefined}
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

function DataTablesSection({ api, app }: { api: ApiClient; app: DataAppDetail }) {
  const list = useTablesQuery(api, app.slug)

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
        state={
          list.isPending
            ? 'loading'
            : list.isError
              ? 'failed'
              : (list.data?.tables ?? []).length === 0
                ? 'empty'
                : 'ready'
        }
        onRetry={() => void list.refetch()}
        tableClassName="ds-table"
        messages={{
          loading: 'Loading…',
          empty: 'No tables declared yet.',
          failed: list.isError ? `Couldn't load the tables: ${errMessage(list.error)}` : undefined,
        }}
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

export function FilesSection({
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
  const [picked, setPicked] = useState<File | null>(null)
  const [destPath, setDestPath] = useState('')
  const [deleting, setDeleting] = useState<string | null>(null)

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
      setDeleting(null)
      toast('File deleted', 'success')
      return invalidate()
    },
    onError: (e: unknown) => toast.error(errMessage(e)),
  })

  const columns: Column<DataAppFile>[] = [
    { id: 'path', header: 'File', cell: (f) => <FileThumbnail file={f} /> },
    { id: 'size', header: 'Size', cell: (f) => formatBytes(f.size_bytes) },
    { id: 'uploader', header: 'Uploaded by', cell: (f) => f.uploaded_by ?? '—' },
    { id: 'updated', header: 'Updated', cell: (f) => <Timestamp value={f.updated_at} /> },
    {
      id: 'actions',
      header: '',
      cell: (f) => (
        <IconButton
          variant="secondary"
          size="small"
          disabled={remove.isPending}
          label={`Delete file ${f.path}`}
          onClick={() => setDeleting(f.path)}
        >
          <Trash2 aria-hidden size={14} />
        </IconButton>
      ),
    },
  ]

  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        Files this app can read at runtime, served at{' '}
        <code>/apps/{app.slug}/_files/&lt;path&gt;</code>.
      </p>
      {!unavailable &&
        form.body(
          {
            id: 'files-caching',
            title: 'Caching',
            submitLabel: 'Save',
            disableSubmitUntilDirty: true,
            fields: [
              {
                kind: 'select',
                name: 'files_cache_choice',
                label: 'Let browsers keep files for',
                required: true,
                options: FILES_CACHE_OPTIONS,
                help: 'Off means a browser asks for the file again every time. A longer time lets it reuse its copy without asking, so a replaced file can look old for that long.',
              },
              {
                kind: 'number',
                name: 'files_cache_custom_value',
                label: 'Custom time',
                required: true,
                min: 1,
                max: FILES_CACHE_TTL_MAX_SECONDS,
                help: 'Up to 24 hours (1,440 minutes or 86,400 seconds).',
                visibleWhen: (values) => values.files_cache_choice === FILES_CACHE_CUSTOM,
              },
              {
                kind: 'select',
                name: 'files_cache_custom_unit',
                label: 'Unit',
                required: true,
                options: FILES_CACHE_UNIT_OPTIONS,
                visibleWhen: (values) => values.files_cache_choice === FILES_CACHE_CUSTOM,
              },
            ],
            values: {
              files_cache_choice: filesCacheChoice(app.files_cache_ttl_s ?? 0),
              files_cache_custom_value: filesCacheCustomDefaults(app.files_cache_ttl_s ?? 0).value,
              files_cache_custom_unit: filesCacheCustomDefaults(app.files_cache_ttl_s ?? 0).unit,
            },
            onSubmit: async (values) => {
              await client.patch(app.slug, {
                files_cache_ttl_s: filesCacheSecondsToSave(values),
                confirm_broad_share: false,
              })
              toast('Caching settings saved.', 'success')
              await queryClient.invalidateQueries({ queryKey: DETAIL_QUERY_KEY(app.slug) })
            },
          },
          app.slug,
        )}
      {unavailable ? (
        <FilesUnavailableNotice reason={unavailableReason ?? ''} />
      ) : (
        <IndexBody
          columns={columns}
          rows={list.data?.files ?? []}
          rowKey={(f) => f.path}
          state={
            list.isPending
              ? 'loading'
              : list.isError
                ? 'failed'
                : (list.data?.files ?? []).length === 0
                  ? 'empty'
                  : 'ready'
          }
          onRetry={() => void list.refetch()}
          tableClassName="ds-table"
          messages={{
            loading: 'Loading…',
            empty: 'No files yet.',
            failed: list.isError ? `Couldn't load the files: ${errMessage(list.error)}` : undefined,
          }}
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
          <LeaveGuard dirty={picked !== null} />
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
            disabled={upload.isPending}
            disabledReason={
              !picked
                ? 'Choose a file first.'
                : !destPath.trim()
                  ? 'Enter where to put it.'
                  : undefined
            }
          >
            {upload.isPending ? 'Uploading…' : 'Upload'}
          </Button>
        </form>
      )}
      <ConfirmAction
        open={deleting !== null}
        title={`Delete ${deleting ?? ''}?`}
        body="The app can no longer read it, and its link stops working. This cannot be undone."
        confirmLabel="Delete file"
        busyLabel="Deleting…"
        busy={remove.isPending}
        onCancel={() => setDeleting(null)}
        onConfirm={() => {
          if (deleting) remove.mutate(deleting)
        }}
      />
    </div>
  )
}

interface AsideContext {
  api: ApiClient
  canManage: boolean
  isAdmin: boolean
  isOwner: boolean
  instanceName: string
  openShare?: () => void
  onIdentity?: () => void
  onAccess?: () => void
}

function Block({ title, icon, children }: { title: string; icon: ReactNode; children: ReactNode }) {
  return (
    <div className="tw:flex tw:flex-col tw:gap-1.5">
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

export function reachText(app: DataAppDetail, instanceName: string): string {
  const who = whoCanOpen(app.visibility)
  return app.visibility === 'workspace' ? `${who} in ${instanceName}` : who
}

export function checkOf(app: DataAppDetail): { tone: 'warn' | 'neutral'; text: string } {
  if (app.kind === 'linked')
    return { tone: 'neutral', text: 'OK — it runs elsewhere; nothing to check here.' }
  if (app.state === 'running') return { tone: 'neutral', text: 'OK — the app is running.' }
  if (app.state === 'error')
    return { tone: 'warn', text: app.state_detail || 'The last deploy failed.' }
  if (app.state === 'sleeping')
    return { tone: 'neutral', text: 'OK — asleep; it wakes on the next visit.' }
  if (app.state === 'deploying' && app.state_detail === 'waking')
    return { tone: 'neutral', text: 'Starting now.' }
  if (app.state === 'deploying') return { tone: 'neutral', text: 'Deploying now.' }
  if (app.state === 'stopped')
    return { tone: 'warn', text: 'Stopped. Nobody can open it until it is started again.' }
  if (app.state === 'failed') return { tone: 'warn', text: 'The last deploy failed.' }
  return { tone: 'neutral', text: 'Not published yet. Deploy it to open it.' }
}

export const ROLE_LABELS = {
  owner: 'Owner',
  admin: 'Admin',
  collaborator: 'Collaborator',
  viewer: 'Viewer',
} as const

function WhoSeesWhat({ app, ctx }: { app: DataAppDetail; ctx: AsideContext }) {
  const place = useAppDetailPlace()
  const hosted = app.kind === 'hosted'
  const check = checkOf(app)
  const role =
    ROLE_LABELS[app.my_role ?? (ctx.isOwner ? 'owner' : ctx.isAdmin ? 'admin' : 'viewer')]
  const collaborators = useCollaborators(ctx.api, app.slug, ctx.canManage)
  const collaboratorNames = (collaborators.data?.collaborators ?? []).map(collaboratorLabel)
  const canChangeIdentity = ctx.canManage && app.my_role !== 'collaborator'
  const facts: Fact[] = []
  if (hosted) {
    facts.push({
      label: 'Head',
      value: <code>{(app.deployed_sha || '—').slice(0, 7)}</code>,
    })
  }
  facts.push(
    { label: 'Your role', value: role },
    { label: 'Updated', value: <Timestamp value={app.updated_at} /> },
  )
  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      <Block title="Who can open it" icon={<Users aria-hidden size={14} />}>
        <strong style={{ fontSize: 14 }}>{reachText(app, ctx.instanceName)}</strong>
        {ctx.canManage && ctx.openShare && (
          <span>
            <ButtonInline type="button" onClick={ctx.openShare}>
              Change sharing
            </ButtonInline>
          </span>
        )}
      </Block>
      {ctx.canManage && collaboratorNames.length > 0 && (
        <Block title="Who can change it" icon={<Users aria-hidden size={14} />}>
          <span style={{ fontSize: 14, overflowWrap: 'anywhere' }}>
            {collaboratorNames.join(', ')}
          </span>
        </Block>
      )}
      {hosted && (
        <Block title="Data" icon={<Database aria-hidden size={14} />}>
          <strong style={{ fontSize: 14 }}>
            {(ctx.canManage ? readsAs : whatYouSee)({
              dataIdentity: app.data_identity,
              isOwner: ctx.isOwner,
              ownerName: ownerNameOf(app),
              serviceAccountName: app.service_account?.name ?? null,
              serviceAccountActive: app.service_account?.active ?? null,
            })}
          </strong>
          {canChangeIdentity ? (
            <InfoTip label="What does this mean?">
              {IDENTITY_COPY[identityKind(app.data_identity)].long}
            </InfoTip>
          ) : (
            <span style={{ fontSize: 13, color: 'var(--ds-text-muted)' }}>
              {app.service_account
                ? identityNoteServiceAccount(app.service_account)
                : app.data_identity === 'viewer'
                  ? IDENTITY_NOTE_VIEWER
                  : identityNoteOwner(app.owner_email)}
            </span>
          )}
          {ctx.canManage && app.my_role !== 'collaborator' && (
            <span>
              {ctx.onIdentity ? (
                <ButtonInline type="button" onClick={ctx.onIdentity}>
                  Change who the data is read as
                </ButtonInline>
              ) : (
                <Link to={place.route} params={{ slug: app.slug }} hash="identity">
                  Change who the data is read as
                </Link>
              )}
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
          Not shared with any group yet — see{' '}
          {ctx.onAccess ? (
            <ButtonInline type="button" onClick={ctx.onAccess}>
              People &amp; access
            </ButtonInline>
          ) : (
            <Link to={place.route} params={{ slug: app.slug }} hash="access">
              People &amp; access
            </Link>
          )}
          .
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
  const visible = sectionVisibility(app, ctx)
  const summary = ctx.summaries
  if (app.my_labels != null) {
    sections.push({
      id: 'labels',
      title: 'My labels',
      meta: pluralize(app.my_labels.length, 'label'),
      collapsible: 'closed',
      body: <LabelsSection api={ctx.api} app={app} />,
    })
  }
  if (app.kind === 'hosted' && ctx.canManage) {
    sections.push({
      id: 'access',
      icon: <Users aria-hidden size={16} />,
      title: 'People & access',
      meta: accessSummary(app),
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
  if (app.kind === 'hosted' && app.my_role === 'owner' && !app.is_draft) {
    sections.push({
      id: 'handover',
      icon: <Users aria-hidden size={16} />,
      title: 'Hand over',
      meta: 'Offer this app to another person',
      collapsible: 'closed',
      body: (
        <AppTransferControl
          api={ctx.api}
          slug={app.slug}
          ownerId={app.owner_user_id}
          ownerIdentity={app.data_identity === 'owner'}
        />
      ),
    })
  }
  if (app.kind === 'hosted' && ctx.canManage && app.my_role !== 'collaborator') {
    sections.push({
      id: 'identity',
      icon: <Database aria-hidden size={16} />,
      title: 'Data identity',
      meta: identitySummary(app),
      collapsible: 'closed',
      body: (
        <IdentitySection
          api={ctx.api}
          app={app}
          canEdit={ctx.canManage && !app.is_draft}
          isAdmin={ctx.isAdmin}
          canBindServiceAccount={ctx.canBindServiceAccount}
          form={ctx.form}
        />
      ),
    })
  }
  if (visible.agents) {
    sections.push({
      id: 'agents',
      icon: <Bot aria-hidden size={16} />,
      title: 'Agents',
      meta: summary?.agents ?? 'Which agents can read this app',
      collapsible: 'closed',
      body: <AgentAccessBlock api={ctx.api} slug={app.slug} isAdmin={ctx.isAdmin} />,
    })
  }
  if (visible.appMenu) {
    sections.push({
      id: 'app-menu',
      icon: <PanelLeft aria-hidden size={16} />,
      title: 'Left menu',
      meta: summary?.appMenu ?? 'Show this app’s pages as a section of the left menu',
      collapsible: 'closed',
      body: (
        <AppMenuSettings
          api={ctx.api}
          slug={app.slug}
          appName={app.name}
          visibility={app.visibility}
          form={ctx.form}
        />
      ),
    })
  }
  if (app.kind === 'hosted') {
    const codeAtFirst = Boolean(ctx.codeSearch?.file) || window.location.hash === '#code'
    const codeOpen = ctx.codeOpen ?? codeAtFirst
    sections.push({
      id: 'code',
      icon: <Code aria-hidden size={16} />,
      title: 'Code',
      meta: 'Browse the app’s files and what changed in the draft',
      collapsible: codeAtFirst ? 'open' : 'closed',
      open: ctx.onCodeOpenChange ? codeOpen : undefined,
      onOpenChange: ctx.onCodeOpenChange,
      body: (
        <CodeSection
          api={ctx.api}
          app={app}
          active={codeOpen}
          initialPath={ctx.codeSearch?.file}
          initialView={ctx.codeSearch?.view}
          below={
            ctx.canManage && !app.is_draft && app.repo_mode === 'internal' ? (
              <PushAccessSection api={ctx.api} app={app} />
            ) : undefined
          }
        />
      ),
    })
  }
  if (ctx.canManage && app.kind === 'hosted') {
    sections.push({
      id: 'settings',
      icon: <Settings aria-hidden size={16} />,
      title: 'Runtime settings',
      meta: summary?.settings ?? 'Sleep time, size and environment variables',
      collapsible: 'closed',
      body: <SettingsSection api={ctx.api} app={app} isAdmin={ctx.isAdmin} form={ctx.form} />,
    })
    sections.push({
      id: 'environment',
      icon: <KeyRound aria-hidden size={16} />,
      title: 'Variables & secrets',
      meta: summary?.environment ?? 'Values the app reads; secrets are encrypted and write-only',
      collapsible: 'closed',
      body: <EnvironmentSection api={ctx.api} app={app} />,
    })
    sections.push({
      id: 'deployments',
      icon: <History aria-hidden size={16} />,
      title: 'Deployments',
      meta: 'Every version, and rolling back to an earlier one',
      collapsible: 'closed',
      body: <DeploymentsSection api={ctx.api} app={app} canChat={ctx.canChat} />,
    })
    if (visible.jobs) {
      sections.push({
        id: 'jobs',
        icon: <Timer aria-hidden size={16} />,
        title: 'Jobs',
        meta: summary?.jobs ?? 'Commands the app runs on a schedule',
        collapsible: jobRunLink() || window.location.hash === '#jobs' ? 'open' : 'closed',
        body: <JobsSection api={ctx.api} app={app} />,
      })
    }
    if (visible.tables) {
      sections.push({
        id: 'data-tables',
        icon: <Table aria-hidden size={16} />,
        title: 'App-owned tables',
        meta: summary?.tables ?? 'Tables the app writes its own data to',
        collapsible: 'closed',
        body: <DataTablesSection api={ctx.api} app={app} />,
      })
    }
    sections.push({
      id: 'files',
      icon: <FileText aria-hidden size={16} />,
      title: 'Files',
      meta: summary?.files ?? 'Uploads the app can read at runtime',
      collapsible: 'closed',
      body: <FilesSection api={ctx.api} app={app} form={ctx.form} />,
    })
    if (!app.is_draft) {
      sections.push({
        id: 'usage',
        icon: <BarChart3 aria-hidden size={16} />,
        title: 'Usage',
        meta: 'How often the app is opened and by whom',
        collapsible: 'closed',
        body: <UsageSection api={ctx.api} app={app} form={ctx.form} />,
      })
      sections.push({
        id: 'query-cost',
        icon: <Coins aria-hidden size={16} />,
        title: 'Query cost',
        meta: 'Queries the app ran, data scanned and who was using it',
        collapsible: 'closed',
        body: <QueryCostSection api={ctx.api} app={app} />,
      })
    }
    if (visible.alerts) {
      sections.push({
        id: 'alerts',
        icon: <Bell aria-hidden size={16} />,
        title: 'Alerts',
        meta:
          summary?.alerts ??
          'Tell the owner when a deploy succeeds or fails and when the app errors',
        collapsible: 'closed',
        body: <AlertsSection api={ctx.api} app={app} />,
      })
    }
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
