import {
  Button,
  Checkbox,
  Combobox,
  FormGroup,
  Label,
  Select,
  Textarea,
  TextInput,
} from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { ApiError } from '../../api/errors'
import { currentBrand } from '../../brand'
import {
  ConfirmAction,
  CopyValue,
  Note,
  ResourceChip,
  ResourceGroup,
  ResultDialog,
  StateView,
  matchesAllTerms,
} from '../../patterns'
import { pluralize } from '../../patterns/pluralize'
import { AppLink } from '../../patterns/AppLink'
import { ErrorLine, FormDialog } from '../admin-users/dialogs'
import type { AdminGroup, CreatedToken, ServiceAccount, TokenKind } from '../admin-users/types'
import { JOB_RIGHT_WORDS, accountName, activeTokens, boundAppHref, scopeWords } from './sections'
import {
  READ_DATA_SCOPE,
  type SiteRegistrarConnection,
  type AccountChange,
  type AccountBoundApp,
  type MintRequest,
  type NewServiceAccount,
  type ServiceAccountDetail,
} from './types'

export const PURPOSE_MAX_LENGTH = 500
const MAX_TOKEN_DAYS = 365
const NOT_OWNERS = new Set(['Admin', 'Everyone', 'Super Admin'])

export interface GroupsState {
  data: AdminGroup[] | undefined
  isError: boolean
  refetch: () => unknown
}

interface OwnerOption {
  id: string | null
  name: string
}

const ADMIN_OWNER: OwnerOption = { id: null, name: 'Admin' }

function canOwn(group: AdminGroup): boolean {
  return !(group.is_system && NOT_OWNERS.has(group.name))
}

function ownerChoice(
  ownerGroupId: string | null | undefined,
  groups: AdminGroup[] | undefined,
): string | null {
  const owner = (groups ?? []).find((group) => group.id === ownerGroupId)
  return owner && canOwn(owner) ? owner.id : null
}

function OwnerGroupField({
  id,
  groups,
  value,
  unowned,
  onChange,
}: {
  id: string
  groups: GroupsState
  value: string | null
  unowned: boolean
  onChange: (groupId: string | null) => void
}) {
  const options = [
    ADMIN_OWNER,
    ...(groups.data ?? [])
      .filter(canOwn)
      .map((group) => ({ id: group.id, name: group.display_name || group.name })),
  ]
  return (
    <FormGroup>
      <Label htmlFor={groups.data ? id : undefined}>Owner group</Label>
      {groups.data ? (
        <Combobox<OwnerOption>
          id={id}
          items={options}
          value={unowned ? null : (options.find((option) => option.id === value) ?? ADMIN_OWNER)}
          placeholder={unowned ? 'No owner' : undefined}
          allowClear={false}
          filter={(option, query) => matchesAllTerms(option.name, query)}
          itemToStringLabel={(option) => option.name}
          isItemEqualToValue={(a, b) => a.id === b.id}
          empty="No group matches that search."
          onValueChange={(next) => {
            if (next) onChange(next.id)
          }}
        />
      ) : groups.isError ? (
        <StateView
          state="failed"
          message="Couldn't load the groups, so you can't pick an owner group now."
          action={
            <Button
              type="button"
              variant="secondary"
              size="small"
              onClick={() => void groups.refetch()}
            >
              Try again
            </Button>
          }
        />
      ) : (
        <StateView state="loading" message="Loading groups…" />
      )}
      <FormGroup.Help>
        The team answerable for it. Admin owns it unless you pick one.
      </FormGroup.Help>
    </FormGroup>
  )
}

const JOB_RIGHTS: { scope: string; label: string; description: string }[] = [
  {
    scope: 'write:own-groups',
    label: JOB_RIGHT_WORDS['write:own-groups'],
    description: 'Create owned groups only it can change, set their members and delete them.',
  },
  {
    scope: 'read:user-lookup',
    label: JOB_RIGHT_WORDS['read:user-lookup'],
    description: 'Find the id of a person by id, email or linked identity, exact match only.',
  },
  {
    scope: 'write:service-problems',
    label: JOB_RIGHT_WORDS['write:service-problems'],
    description:
      'Tell every admin in their inbox when a job of the app hits a problem it cannot fix.',
  },
  {
    scope: 'write:access-policies',
    label: JOB_RIGHT_WORDS['write:access-policies'],
    description:
      'Replace the access policy of the tables an admin allowed it to write, with the same checks as an admin edit.',
  },
]

function JobRightsField({
  value,
  onChange,
  policyWritesEnabled,
}: {
  value: string[]
  onChange: (value: string[]) => void
  policyWritesEnabled: boolean
}) {
  return (
    <FormGroup>
      <Label>Job rights</Label>
      {JOB_RIGHTS.filter(
        (right) => policyWritesEnabled || right.scope !== 'write:access-policies',
      ).map((right) => (
        <Checkbox
          key={right.scope}
          checked={value.includes(right.scope)}
          description={right.description}
          onCheckedChange={(on) =>
            onChange(
              on === true
                ? [...value.filter((scope) => scope !== right.scope), right.scope].sort()
                : value.filter((scope) => scope !== right.scope),
            )
          }
        >
          {right.label}
        </Checkbox>
      ))}
      <FormGroup.Help>
        Only the jobs of apps bound to this account get these, on each run's own token.
      </FormGroup.Help>
    </FormGroup>
  )
}

function PurposeField({
  id,
  value,
  onChange,
}: {
  id: string
  value: string
  onChange: (value: string) => void
}) {
  return (
    <FormGroup>
      <Label htmlFor={id}>Purpose</Label>
      <Textarea
        id={id}
        value={value}
        maxLength={PURPOSE_MAX_LENGTH}
        placeholder="What it does, such as Nightly group sync"
        onValueChange={onChange}
      />
    </FormGroup>
  )
}

function slugify(name: string): string {
  return name
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
}

export function CreateServiceAccountDialog({
  open,
  busy,
  error,
  accountsV2,
  jobsEnabled = false,
  policyWritesEnabled = false,
  groups,
  onCancel,
  onSubmit,
}: {
  open: boolean
  busy: boolean
  error: string | null
  accountsV2: boolean
  jobsEnabled?: boolean
  policyWritesEnabled?: boolean
  groups: GroupsState
  onCancel: () => void
  onSubmit: (body: NewServiceAccount) => void
}) {
  const [name, setName] = useState('')
  const [slug, setSlug] = useState('')
  const [slugTouched, setSlugTouched] = useState(false)
  const [purpose, setPurpose] = useState('')
  const [owner, setOwner] = useState<string | null>(null)
  const [ownGroup, setOwnGroup] = useState(true)
  const [jobRights, setJobRights] = useState<string[]>([])
  useEffect(() => {
    if (open) {
      setJobRights([])
      setName('')
      setSlug('')
      setSlugTouched(false)
      setPurpose('')
      setOwner(null)
      setOwnGroup(true)
    }
  }, [open])
  const submit = () =>
    onSubmit({
      name: name.trim(),
      slug: slug.trim(),
      ...(accountsV2 && purpose.trim() ? { purpose: purpose.trim() } : {}),
      ...(accountsV2 && owner ? { owner_group_id: owner } : {}),
      ...(accountsV2 ? { create_group: ownGroup } : {}),
      ...(jobsEnabled && jobRights.length > 0 ? { job_scopes: jobRights } : {}),
    })
  return (
    <FormDialog
      open={open}
      title="New service account"
      body={
        <>
          Headless identity for CI and integrations. Give it access to data in{' '}
          <AppLink href="/admin/access">Access</AppLink>.
        </>
      }
      initialFocusId="sa-name"
      busy={busy}
      submitLabel="Create"
      busyLabel="Creating…"
      onCancel={onCancel}
      disabled={!name.trim() || !slug.trim()}
      onSubmit={submit}
    >
      <FormGroup>
        <Label htmlFor="sa-name">Name</Label>
        <TextInput
          id="sa-name"
          value={name}
          placeholder="CI Bot"
          autoComplete="off"
          onValueChange={(value) => {
            setName(value)
            if (!slugTouched) setSlug(slugify(value))
          }}
        />
      </FormGroup>
      <FormGroup>
        <Label htmlFor="sa-slug">Slug</Label>
        <TextInput
          id="sa-slug"
          value={slug}
          placeholder="ci-bot"
          autoComplete="off"
          onValueChange={(value) => {
            setSlugTouched(true)
            setSlug(value)
          }}
        />
        <FormGroup.Help>{`Its email will be ${slug || '<slug>'}@service.local`}</FormGroup.Help>
      </FormGroup>
      {accountsV2 && (
        <>
          <PurposeField id="sa-purpose" value={purpose} onChange={setPurpose} />
          <OwnerGroupField
            id="sa-owner"
            groups={groups}
            value={owner}
            unowned={false}
            onChange={setOwner}
          />
          <Checkbox
            checked={ownGroup}
            description="Grant it what it needs there, so everything it reaches is on one line of Access."
            onCheckedChange={(on) => setOwnGroup(on === true)}
          >
            {`Create its own group svc:${slug || '<slug>'}`}
          </Checkbox>
        </>
      )}
      {jobsEnabled && (
        <JobRightsField
          value={jobRights}
          onChange={setJobRights}
          policyWritesEnabled={policyWritesEnabled}
        />
      )}
      <ErrorLine message={error} />
    </FormDialog>
  )
}

export function EditDialog({
  account,
  open,
  jobsEnabled = false,
  policyWritesEnabled = false,
  groups,
  busy,
  error,
  onCancel,
  onSubmit,
}: {
  account: ServiceAccountDetail
  open: boolean
  jobsEnabled?: boolean
  policyWritesEnabled?: boolean
  groups: GroupsState
  busy: boolean
  error: string | null
  onCancel: () => void
  onSubmit: (change: AccountChange) => void
}) {
  const [purpose, setPurpose] = useState(account.purpose ?? '')
  const [picked, setPicked] = useState<{ owner: string | null } | null>(null)
  const [jobRights, setJobRights] = useState<string[]>(account.job_scopes ?? [])
  useEffect(() => {
    if (open) {
      setPurpose(account.purpose ?? '')
      setPicked(null)
      setJobRights(account.job_scopes ?? [])
    }
  }, [open, account.purpose, account.job_scopes])
  const owner = picked ? picked.owner : ownerChoice(account.owner_group_id, groups.data)
  return (
    <FormDialog
      open={open}
      title="Edit service account"
      body={`For ${accountName(account)}`}
      busy={busy}
      submitLabel="Save"
      busyLabel="Saving…"
      initialFocusId="sa-edit-purpose"
      onCancel={onCancel}
      onSubmit={() =>
        onSubmit({
          purpose: purpose.trim() || null,
          ...(picked ? { owner_group_id: picked.owner } : {}),
          ...(jobsEnabled ? { job_scopes: jobRights } : {}),
        })
      }
    >
      <PurposeField id="sa-edit-purpose" value={purpose} onChange={setPurpose} />
      <OwnerGroupField
        id="sa-edit-owner"
        groups={groups}
        value={owner}
        unowned={!picked && !account.owner_group_id}
        onChange={(next) => setPicked({ owner: next })}
      />
      {jobsEnabled && (
        <JobRightsField
          value={jobRights}
          onChange={setJobRights}
          policyWritesEnabled={policyWritesEnabled}
        />
      )}
      <ErrorLine message={error} />
    </FormDialog>
  )
}

export interface SiteRegistrarChoice {
  connections: SiteRegistrarConnection[] | undefined
  failed: boolean
  retry: () => unknown
}

export function useSiteRegistrarChoice(
  load: (service_account_id: string) => Promise<SiteRegistrarConnection[]>,
  service_account_id: string | null,
  enabled: boolean,
): SiteRegistrarChoice | undefined {
  const query = useQuery({
    queryKey: ['service-accounts', 'site-registrar-connections', service_account_id],
    queryFn: () => load(service_account_id as string),
    enabled: enabled && service_account_id !== null,
  })
  if (!enabled) return undefined
  return { connections: query.data, failed: query.isError, retry: query.refetch }
}

export interface DirectorySourceChoice {
  sources: string[] | undefined
  failed: boolean
}

export function useDirectorySourceChoice(
  load: () => Promise<string[]>,
  open: boolean,
  enabled: boolean,
): DirectorySourceChoice | undefined {
  const query = useQuery({
    queryKey: ['service-accounts', 'directory-sources'],
    queryFn: load,
    enabled: enabled && open,
    retry: false,
  })
  if (!enabled) return undefined
  return { sources: query.data, failed: query.isError }
}

const DIRECTORY_SOURCE_MAX = 64

function directorySourceProblem(source: string): string | null {
  if (!source) return 'Pick the directory source the job refreshes, or type a new one.'
  if (source.length > DIRECTORY_SOURCE_MAX || source.includes('/'))
    return `A source name has 1 to ${DIRECTORY_SOURCE_MAX} characters and no slash.`
  if (source === 'admin' || source.startsWith('sync:'))
    return `${currentBrand().full} keeps “admin” and names starting with “sync:” for itself.`
  return null
}

function kindItems(accountsV2: boolean, siteRegistration: boolean, directoryImport: boolean) {
  return [
    { value: 'general', label: accountsV2 ? 'General' : 'General (expires in 90 days)' },
    {
      value: 'telemetry',
      label: 'Session telemetry (never expires; can only send Claude Code and Codex sessions)',
    },
    ...(siteRegistration
      ? [
          {
            value: 'sharepoint_sites',
            label: 'SharePoint site registration',
          },
        ]
      : []),
    ...(directoryImport ? [{ value: 'directory_import', label: 'Directory import' }] : []),
  ]
}

function DirectorySourceField({
  choice,
  value,
  onChange,
  problem,
}: {
  choice: DirectorySourceChoice
  value: string
  onChange: (source: string) => void
  problem: string | null
}) {
  const sources = choice.sources ?? []
  return (
    <FormGroup state={problem ? 'error' : undefined}>
      <Label htmlFor="mint-source">Directory source</Label>
      <Combobox<string>
        id="mint-source"
        items={sources}
        value={value || null}
        isLoading={choice.sources === undefined && !choice.failed}
        state={problem ? 'error' : 'default'}
        allowCreate
        canCreate={(query) => query.trim() !== '' && !sources.includes(query.trim())}
        queryToCreateLabel={(query) => `New source “${query.trim()}”`}
        queryToCreateValue={(query) => query.trim()}
        filter={(option, query) => matchesAllTerms(option, query)}
        itemToStringLabel={(option) => option}
        empty="No imported source matches. Type its name to use a new one."
        onValueChange={(next) => onChange(next ?? '')}
      />
      <FormGroup.Help>
        {choice.failed
          ? 'Couldn’t load the directory’s sources. Type the name the job imports under.'
          : 'The token replaces the people and absences of this one source and can do nothing else. A new name becomes a source with its first import.'}
      </FormGroup.Help>
      {problem && <FormGroup.Error>{problem}</FormGroup.Error>}
    </FormGroup>
  )
}

function SiteConnectionField({
  choice,
  accountId,
  value,
  onChange,
  missing,
}: {
  choice: SiteRegistrarChoice
  accountId: string
  value: string
  onChange: (id: string) => void
  missing: boolean
}) {
  if (choice.failed)
    return (
      <StateView
        state="failed"
        message="Couldn’t load the SharePoint connections."
        action={
          <Button variant="secondary" onClick={() => choice.retry()}>
            Try again
          </Button>
        }
      />
    )
  if (choice.connections === undefined)
    return <StateView state="loading" message="Loading SharePoint connections" />
  if (choice.connections.length === 0)
    return (
      <>
        <Note
          tone={missing ? 'warn' : 'neutral'}
          heading={
            missing
              ? 'Name this account on a connection before minting'
              : 'No SharePoint connection names this account yet'
          }
        >
          Name it as a site registrar on the SharePoint connection, with the groups that read each
          new site. The command replaces the connection’s current registrars and groups, so list any
          it already has too.
        </Note>
        <CopyValue
          label="Command"
          value={`agnes admin sharepoint site registration <connection-id> --service-account ${accountId} --group <group-id>`}
        />
      </>
    )
  return (
    <FormGroup state={missing ? 'error' : undefined}>
      <Label htmlFor="mint-connection">SharePoint connection</Label>
      <Select
        id="mint-connection"
        items={choice.connections.map((connection) => ({
          value: connection.id,
          label: connection.name,
        }))}
        value={value}
        onValueChange={(next) => onChange(String(next))}
      />
      <FormGroup.Help>
        The token adds, removes and lists this connection’s sites and can do nothing else.
      </FormGroup.Help>
      {missing && <FormGroup.Error>Pick the connection the token is for.</FormGroup.Error>}
    </FormGroup>
  )
}

export function telemetrySetup(origin: string, token: string): string {
  return [
    'Claude Code (env in managed-settings.json):',
    `OTEL_EXPORTER_OTLP_ENDPOINT=${origin}/api/otlp`,
    `OTEL_EXPORTER_OTLP_HEADERS=Authorization=Bearer ${token}`,
    '',
    'Codex (config.toml):',
    '[otel.exporter.otlp-http]',
    `endpoint = "${origin}/api/otlp/v1/logs"`,
    'protocol = "binary"',
    `headers = { "Authorization" = "Bearer ${token}" }`,
  ].join('\n')
}

function parseDays(days: string): { days: number | null } | { problem: string } {
  const value = days.trim()
  if (!value) return { days: null }
  const count = /^\d+$/.test(value) ? Number(value) : Number.NaN
  if (count >= 1 && count <= MAX_TOKEN_DAYS) return { days: count }
  return { problem: `Whole days from 1 to ${MAX_TOKEN_DAYS}, or leave it empty.` }
}

export function MintTokenDialog({
  account,
  busy,
  error,
  minted,
  accountsV2,
  siteRegistration,
  directorySources,
  onCancel,
  onSubmit,
}: {
  account: ServiceAccount | ServiceAccountDetail | null
  busy: boolean
  error: string | null
  minted: { token: CreatedToken; kind: TokenKind } | null
  accountsV2: boolean
  siteRegistration?: SiteRegistrarChoice
  directorySources?: DirectorySourceChoice
  onCancel: () => void
  onSubmit: (request: MintRequest) => void
}) {
  const label = account ? accountName(account) : ''
  const accountId = account?.id ?? null
  const [name, setName] = useState('')
  const [kind, setKind] = useState<TokenKind>('general')
  const [days, setDays] = useState('')
  const [readOnly, setReadOnly] = useState(true)
  const [connectionId, setConnectionId] = useState('')
  const [source, setSource] = useState('')
  const [tried, setTried] = useState(false)
  useEffect(() => {
    if (accountId) {
      setName('')
      setKind('general')
      setDays('')
      setReadOnly(true)
      setConnectionId('')
      setSource('')
      setTried(false)
    }
  }, [accountId])
  if (account && minted) {
    const scopes = minted.token.scopes ?? []
    return (
      <ResultDialog title="Token minted" closeLabel="Done" onClose={onCancel}>
        <p>{`For ${label}`}</p>
        <p>This secret is shown once — copy it now.</p>
        <CopyValue label="Token" value={minted.token.token} secret />
        {scopes.length > 0 && <p>{`It can only do this: ${scopes.map(scopeWords).join(', ')}.`}</p>}
        {minted.kind === 'telemetry' && (
          <>
            <CopyValue
              label="Setup"
              value={telemetrySetup(window.location.origin, minted.token.token)}
            />
            <small>
              Claude Code also needs the telemetry switches (CLAUDE_CODE_ENABLE_TELEMETRY and the
              exporter settings) and Codex the [otel] table, as listed in the administrator guide
              for managed machines. Each machine also sets
              OTEL_RESOURCE_ATTRIBUTES=agnes.user=&lt;that person&apos;s e-mail&gt; so its sessions
              are attributed to them.
            </small>
          </>
        )}
      </ResultDialog>
    )
  }
  const forSites = kind === 'sharepoint_sites'
  const forDirectory = kind === 'directory_import'
  const scoped = accountsV2 && kind === 'general'
  const lifetime = scoped || forSites || forDirectory ? parseDays(days) : { days: null }
  const nameMissing = tried && !forSites && !name.trim()
  const connectionMissing = tried && forSites && !connectionId
  const sourceProblem = forDirectory ? directorySourceProblem(source.trim()) : null
  const submit = () => {
    setTried(true)
    if ('problem' in lifetime) return
    if (forSites) {
      if (connectionId) onSubmit({ kind, connectionId, expiresInDays: lifetime.days })
      return
    }
    if (!name.trim()) return
    if (forDirectory) {
      if (!sourceProblem)
        onSubmit({ kind, name: name.trim(), source: source.trim(), expiresInDays: lifetime.days })
      return
    }
    onSubmit(
      kind === 'telemetry'
        ? { kind, name: name.trim() }
        : {
            kind,
            name: name.trim(),
            scopes: scoped && readOnly ? [READ_DATA_SCOPE] : [],
            expiresInDays: lifetime.days,
          },
    )
  }
  const lifetimeField = (
    <FormGroup state={'problem' in lifetime ? 'error' : undefined}>
      <Label htmlFor="mint-days">Expires after</Label>
      <FormGroup.TextInput
        id="mint-days"
        inputMode="numeric"
        value={days}
        rightSuffix="days"
        autoComplete="off"
        onValueChange={setDays}
      />
      <FormGroup.Help>
        Empty means the service account token lifetime in Instance settings, 90 days by default. At
        most 365 days.
      </FormGroup.Help>
      {'problem' in lifetime && <FormGroup.Error>{lifetime.problem}</FormGroup.Error>}
    </FormGroup>
  )
  return (
    <FormDialog
      open={account !== null}
      title="Mint token"
      body={`For ${label}`}
      initialFocusId="mint-name"
      busy={busy}
      submitLabel="Mint token"
      busyLabel="Minting…"
      onCancel={onCancel}
      onSubmit={submit}
    >
      {!forSites && (
        <FormGroup state={nameMissing ? 'error' : undefined}>
          <Label htmlFor="mint-name">Token name</Label>
          <FormGroup.TextInput
            id="mint-name"
            value={name}
            autoComplete="off"
            onValueChange={setName}
          />
          {nameMissing && <FormGroup.Error>A token name is required.</FormGroup.Error>}
        </FormGroup>
      )}
      <FormGroup>
        <Label htmlFor="mint-kind">Kind</Label>
        <Select
          id="mint-kind"
          items={kindItems(
            accountsV2,
            siteRegistration !== undefined,
            accountsV2 && directorySources !== undefined,
          )}
          value={kind}
          onValueChange={(value) => {
            const next = value as TokenKind
            setKind(next)
            if (next === 'telemetry' && !name.trim())
              setName(Array.from(`telemetry · ${label}`).slice(0, 200).join(''))
          }}
        />
      </FormGroup>
      {scoped && (
        <>
          <Checkbox
            checked={readOnly}
            description="Queries, the catalog, table schemas and samples. Untick it and the token can do everything the account may."
            onCheckedChange={(on) => setReadOnly(on === true)}
          >
            Only read data
          </Checkbox>
          {lifetimeField}
        </>
      )}
      {forSites && siteRegistration && (
        <>
          <SiteConnectionField
            choice={siteRegistration}
            accountId={accountId ?? ''}
            value={connectionId}
            onChange={setConnectionId}
            missing={connectionMissing}
          />
          {(siteRegistration.connections?.length ?? 0) > 0 && lifetimeField}
        </>
      )}
      {forDirectory && directorySources && (
        <>
          <DirectorySourceField
            choice={directorySources}
            value={source}
            onChange={setSource}
            problem={tried ? sourceProblem : null}
          />
          {lifetimeField}
        </>
      )}
      <ErrorLine message={error} />
    </FormDialog>
  )
}

function deactivateText(account: ServiceAccountDetail | undefined, now: number): string {
  const tokens = account ? activeTokens(account, now) : 0
  const stop =
    tokens > 0
      ? `Its ${pluralize(tokens, 'active token stops', 'active tokens stop')} working at once.`
      : 'Every token it holds stops working at once.'
  return `${stop} Its groups and tokens stay, so you can activate it again.`
}

function cannotHaveApps(error: unknown): boolean {
  return error instanceof ApiError && (error.status === 404 || error.status === 501)
}

export function useBoundApps(
  loadApps: (service_account_id: string) => Promise<AccountBoundApp[]>,
  accountId: string | null,
) {
  const query = useQuery({
    queryKey: ['admin-bound-apps', accountId ?? ''],
    queryFn: () => loadApps(accountId ?? ''),
    enabled: accountId !== null,
    staleTime: 0,
    retry: (count, error) => !cannotHaveApps(error) && count < 1,
  })
  const apps = query.data ?? []
  const unknown = query.isFetching || (query.isError && !cannotHaveApps(query.error))
  return { query, apps, blocked: accountId !== null && unknown }
}

export function BoundAppsWarning({
  bound,
  action,
}: {
  bound: ReturnType<typeof useBoundApps>
  action: 'Deactivating' | 'Deleting'
}) {
  const { query, apps } = bound
  if (query.fetchStatus === 'idle' && query.isPending) return null
  if (query.isPending)
    return <StateView state="loading" message="Checking which apps run as this account" />
  if (query.isError)
    return cannotHaveApps(query.error) ? null : (
      <StateView
        state="failed"
        message="Could not check which apps run as this account."
        action={
          <Button type="button" variant="secondary" size="small" onClick={() => query.refetch()}>
            Try again
          </Button>
        }
      />
    )
  if (apps.length === 0) return null
  return (
    <>
      <p>
        {apps.length === 1 ? 'This app runs' : `These ${apps.length} apps run`} as this account.{' '}
        {action === 'Deactivating'
          ? 'Deactivating it takes away their access, so they stop reading data. Activating it again does not give the access back: redeploy each app.'
          : 'Deleting it takes away their access for good, so they stop reading data. Bind each app to another account or back to its owner first.'}
      </p>
      <ResourceGroup label="Apps">
        {apps.map((app) => (
          <ResourceChip
            key={app.slug}
            kind="app"
            size="sm"
            name={app.name}
            title={`${app.name} · ${app.state_label}`}
            href={boundAppHref(app.slug)}
          />
        ))}
      </ResourceGroup>
    </>
  )
}

export function DeactivateAccountDialog({
  account,
  detail,
  loadApps,
  busy,
  onCancel,
  onConfirm,
}: {
  account: { id: string; name?: string | null; email: string } | null
  detail?: ServiceAccountDetail
  loadApps: (service_account_id: string) => Promise<AccountBoundApp[]>
  busy: boolean
  onCancel: () => void
  onConfirm: () => void
}) {
  const bound = useBoundApps(loadApps, account?.id ?? null)
  const now = Date.now()
  return (
    <ConfirmAction
      open={account !== null}
      title={account ? `Deactivate ${accountName(account)}?` : ''}
      body={deactivateText(detail, now)}
      confirmLabel="Deactivate"
      busyLabel="Working…"
      busy={busy}
      confirmDisabled={bound.blocked}
      onCancel={onCancel}
      onConfirm={onConfirm}
    >
      <BoundAppsWarning bound={bound} action="Deactivating" />
    </ConfirmAction>
  )
}
