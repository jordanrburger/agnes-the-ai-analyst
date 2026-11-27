import { Checkbox, FormGroup, Label, Select, TextInput } from '@keboola/design'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useRef, useState, type ReactNode } from 'react'
import { ApiError } from '../../api/errors'
import {
  AppLink,
  ChoiceList,
  FactList,
  LogoOrMonogram,
  Note,
  PanelSteps,
  StateView,
  type PanelStep,
} from '../../patterns'
import { TreePicker, type TreeNode, type TreePick } from '../../patterns/TreePicker'
import type { AdminDataSourcesClient } from './api'
import {
  LEAVE_OUT,
  commitBundle,
  existingValue,
  planOf,
  seedByBucket,
  seedExisting,
  seedNone,
  seedOne,
  unnamedProblem,
  writeGrants,
  type Board,
  type Bundled,
  type FailedGrant,
  type BundleTable,
  type Plan,
  type Shares,
  type Tray,
} from './bundle'
import {
  ConnectError,
  EMPTY_KEBOOLA_FORM,
  checkKeboolaForm,
  connectKeboola,
  type Connected,
  type KeboolaForm,
} from './connect'
import {
  bqRegisterBody,
  bqRowKey,
  checkBqRows,
  connectionMode,
  defaultConnection,
  planBigQuerySave,
  refusalText,
  widenTables,
  type BqRow,
  type EnforcementMode,
} from './bigquery'
import { BigQueryConnectBody, BigQueryTablesBody } from './BigQuerySteps'
import { BundleBody, PackagesOutcome, ShareBody, type Seed } from './PackageSteps'
import {
  EMPTY_SF_FORM,
  SF_MODES,
  ConnectionSaveError,
  checkSfForm,
  checkSfRows,
  connectSemantic,
  isSchemaKey,
  saveSnowflake,
  schemaNodes,
  searchSfTables,
  sfFormFrom,
  sfPickFor,
  sfRegisterBody,
  sfSelectedKeys,
  sfTableName,
  sfTableNodes,
  toggleSchema,
  type Confirmations,
  type SemanticNote,
  type SfForm,
  type SfMode,
  type SfPick,
  type SfRefusal,
  type SfRow,
} from './snowflake'
import { SnowflakeConnectBody, SnowflakeTablesBody } from './SnowflakeSteps'
import {
  EMPTY_DBX_FORM,
  checkDbxForm,
  checkDbxRows,
  dbxFormFrom,
  dbxRegisterBody,
  dbxRowKey,
  dbxTableName,
  saveDatabricks,
  type DbxForm,
  type DbxRow,
} from './databricks'
import { DatabricksConnectBody, DatabricksTablesBody } from './DatabricksSteps'
import {
  QUERY_MODES,
  bucketNodes,
  isBucketKey,
  pickFor,
  registryId,
  passesRegisterCheck,
  registerBody,
  searchTables,
  selectedKeys,
  tableNodes,
  toggleBucket,
  type QueryMode,
  type TablePick,
} from './tablePicks'
import type { DataSource, RegisterTableBody, RegisteredTable, RegistryRow } from './types'
import { responseWarnings } from '../admin-tables/register'
import { toast } from '../../patterns/toast'
import { pluralWord, pluralize } from '../../patterns/pluralize'

import {
  DOCUMENT_SOURCES,
  draftSettings,
  documentDraftDestinationOptions,
  documentDraftErrors,
  emptyDocumentDraft,
  isDocumentSource,
  type DocumentSourceType,
} from './documentSources'
import { DocumentSourceFields, useSharePointFolders } from './DocumentSourceFields'
import { providerLogo, providerSeed } from './providers'

type Family =
  | Exclude<DocumentSourceType, 'google_drive_documents' | 'sharepoint_documents'>
  | 'keboola'
  | 'bigquery'
  | 'snowflake'
  | 'databricks'
  | 'sharepoint'
  | 'claude_enterprise'
  | 'google_drive'
  | 'csv'
  | 'jira'
type Choice = Family | `project:${string}`
type ConnectionMethod = 'native' | 'reader'

const CONNECTION_METHODS = {
  confluence: {
    documentKind: 'confluence',
    items: [
      {
        value: 'native',
        title: 'Use a service account',
        description:
          'Reads one space as an Atlassian service account. Everyone with access to the destination Collection sees the synced pages.',
      },
      {
        value: 'reader',
        title: 'Use each reader’s Atlassian account',
        description:
          'Reads as each reader’s own Atlassian account. Each reader sees only the pages their account can open.',
      },
    ],
  },
  google_drive: {
    documentKind: 'google_drive_documents',
    items: [
      {
        value: 'native',
        title: 'Use a service account',
        description:
          'Reads one folder as a Google service account. Everyone with access to the destination Collection sees the synced Google Docs.',
      },
      {
        value: 'reader',
        title: 'Use each reader’s Google account',
        description:
          'Reads as each reader’s own Google account. Each reader sees only the files their account can open.',
      },
    ],
  },
  sharepoint: {
    documentKind: 'sharepoint_documents',
    items: [
      {
        value: 'native',
        title: 'Connect a SharePoint tenant',
        description:
          'Reads selected sites, libraries or folders as a Microsoft Entra app. Choose Collection sharing or keep SharePoint document permissions.',
      },
      {
        value: 'reader',
        title: 'Use an existing SharePoint folder',
        description:
          'Reads a confirmed folder of an existing connection as each reader’s own Microsoft account. Each reader sees only what their account can open.',
      },
    ],
  },
} as const

const FAMILIES: readonly Family[] = [
  'keboola',
  'bigquery',
  'snowflake',
  'databricks',
  'sharepoint',
  'claude_enterprise',
  'google_drive',
  'confluence',
  'csv',
  'jira',
]

const WAIT_FOR_DOCUMENT_DESTINATIONS = 'Wait for the destination collections to load.'
const RELOAD_DOCUMENT_DESTINATIONS = 'Reload the destination collections before saving.'
const CHOOSE_CONNECTION_METHOD = 'Choose a connection method.'

export function initialChoice(add: string | undefined): Choice {
  if (add?.startsWith('project:') && add.length > 'project:'.length) return add as Choice
  return FAMILIES.find((f) => f === add) ?? (add === 'local' ? 'csv' : 'keboola')
}

interface Registered {
  ok: string[]
  already: string[]
  failed: { name: string; error: string }[]
  unqueryable: { name: string; error: string }[]
  syncError: string | null
}

const NOTHING_REGISTERED: Registered = {
  ok: [],
  already: [],
  failed: [],
  unqueryable: [],
  syncError: null,
}

const SHARED_FAILURES = new Set(['<auth>'])

function rebuildError(row: RegisteredTable): string | null {
  const errors = (row as { errors?: { table?: unknown; error?: unknown }[] }).errors ?? []
  const own = errors.find(
    (e) =>
      typeof e.error === 'string' &&
      (e.table === row.id ||
        e.table === row.view_name ||
        (typeof e.table === 'string' && SHARED_FAILURES.has(e.table))),
  )
  if (own && typeof own.error === 'string') return own.error
  return errors.length === 0 ? (row.message ?? 'The view could not be built.') : null
}

export interface AddSourcePanelProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  client: AdminDataSourcesClient
  availableDocumentSources?: readonly string[]
  sources: readonly DataSource[]
  initial: Choice
  brand: string
  uploadsShared: boolean
  fromPackageBuilder: boolean
  onSharePoint: () => void
  sharePoint: boolean
  onClaudeEnterprise: () => void
  claudeEnterprise: boolean
  onGoogleDrive: () => void
  googleDrive: boolean
  onConfluence: () => void
  confluenceService: boolean
}

interface RegisterItem {
  key: string
  name: string
  bucket: string
  body: RegisterTableBody
  matches: (row: RegistryRow) => boolean
}

const EMPTY_BQ_ROWS: readonly BqRow[] = [1, 2, 3].map((n) => ({
  key: `bq-row-${n}`,
  dataset: '',
  table: '',
}))

const EMPTY_DBX_ROWS: readonly DbxRow[] = [1, 2, 3].map((n) => ({
  key: `dbx-row-${n}`,
  schema: '',
  table: '',
}))
const EMPTY_SF_ROWS: readonly SfRow[] = [{ key: 'sf-row-1', schema: '', table: '', mode: 'remote' }]
const NO_CONFIRMATIONS: Confirmations = { repoint: false, widen: false }

const takenText = (taken: readonly RegisterItem[], fix: string) => {
  const one = taken.length === 1
  return `${taken.map((t) => `“${t.name}”`).join(', ')} ${one ? 'is' : 'are'} already used by another table. ${fix}`
}

interface Settled {
  table: BundleTable
  label: string
}

const PACKAGE_BUILDER_HREF = '/admin/data-packages/new'

const projectChoice = (id: string): Choice => `project:${id}`
const projectId = (choice: Choice) =>
  choice.startsWith('project:') ? choice.slice('project:'.length) : null

const detailOf = (error: unknown) => (error instanceof Error ? error.message : String(error))

function bundleLabel(plan: Plan | null): string {
  const made = plan?.trays.length ?? 0
  const added = plan?.existing.length ?? 0
  if (made === 0 && added === 0) return 'Continue'
  const parts = [
    made > 0 ? `Create ${pluralize(made, 'package')}` : '',
    added > 0 ? `${made > 0 ? 'add' : 'Add'} to ${added} existing` : '',
  ].filter(Boolean)
  return `${parts.join(' · ')} & continue`
}

function ProviderMark({ name, type }: { name: string; type: string }) {
  return <LogoOrMonogram name={name} src={providerLogo(type)} seed={providerSeed(type)} size={32} />
}

function tablesCount(source: DataSource | undefined): string {
  const n = source?.tables?.count ?? 0
  if (n === 0) return 'No tables yet'
  return pluralize(n, 'table')
}

function GuideCsv({ brand, uploadsShared }: { brand: string; uploadsShared: boolean }) {
  return (
    <>
      <p>
        There is nothing to connect. Upload the file and {brand} registers it as a table you can
        query. PDFs and other documents become searchable for your agents.
      </p>
      <p>
        {uploadsShared
          ? 'This instance shares admin uploads with Everyone as soon as they land. You can also add the table to a data package.'
          : 'It starts private to you. When the upload finishes, the Library highlights it: open it to share it, or add the table to a data package to reach everyone the package is shared with.'}
      </p>
      <p>
        If the file is an export from a system you can connect, connect that system instead, so the
        table stays current.
      </p>
    </>
  )
}

function GuideJira() {
  return (
    <>
      <p>
        The Jira connector is configured on the instance (site, credentials and a webhook registered
        in Jira's admin), not through this form. Once wired, issues, sprints and worklogs update as
        they change and surface as ordinary tables you can bundle and share like any other.
      </p>
      <p>
        Setup: whoever deploys the instance sets the <code>JIRA_*</code> variables in its
        environment (site, credentials, webhook secret), then registers a Jira webhook pointing at{' '}
        <code>/webhooks/jira</code> on this instance.
      </p>
    </>
  )
}

function KeboolaFields({
  value,
  onChange,
  brand,
}: {
  value: KeboolaForm
  onChange: (next: KeboolaForm) => void
  brand: string
}) {
  const set = (key: 'name' | 'stackUrl' | 'token' | 'masterToken') => (next: string) =>
    onChange({ ...value, [key]: next })
  return (
    <>
      <FormGroup>
        <Label htmlFor="ds-add-name">Connection name</Label>
        <TextInput
          id="ds-add-name"
          value={value.name}
          onValueChange={set('name')}
          placeholder="e.g. Production (auto-detected if left blank)"
          autoComplete="off"
        />
        <FormGroup.Help>
          Leave blank to use the project name Keboola returns once connected.
        </FormGroup.Help>
      </FormGroup>
      <FormGroup>
        <Label htmlFor="ds-add-stack">Connection URL</Label>
        <TextInput
          id="ds-add-stack"
          value={value.stackUrl}
          onValueChange={set('stackUrl')}
          placeholder="https://connection.keboola.com"
          autoComplete="off"
          spellCheck={false}
          required
        />
      </FormGroup>
      <FormGroup>
        <Label htmlFor="ds-add-token">Storage API token</Label>
        <TextInput
          id="ds-add-token"
          type="password"
          value={value.token}
          onValueChange={set('token')}
          placeholder="Paste token here"
          autoComplete="off"
          required
        />
        <FormGroup.Help>Stored in the server vault, never echoed back.</FormGroup.Help>
      </FormGroup>
      <FormGroup>
        <Checkbox
          id="ds-add-semantic"
          checked={value.semantic}
          onCheckedChange={(on) => onChange({ ...value, semantic: on === true })}
        >
          Also sync business metrics &amp; glossary (semantic layer)
        </Checkbox>
        <FormGroup.Help>
          Keeps this project's metric definitions in {brand} so analysts and agents compute metrics
          one way. Keboola's Metastore requires a second token for this — a project owner token,
          separate from the storage token above. Optional: skip it and tables still work; you can
          set it any time later on this connection.
        </FormGroup.Help>
      </FormGroup>
      {value.semantic && (
        <FormGroup>
          <Label htmlFor="ds-add-master">Semantic-layer token (project owner)</Label>
          <TextInput
            id="ds-add-master"
            type="password"
            value={value.masterToken}
            onValueChange={set('masterToken')}
            placeholder="Paste owner token"
            autoComplete="off"
            autoFocus
          />
          <FormGroup.Help>
            Keboola calls this the project's master token — search your Keboola project for that
            term if "owner token" turns up nothing.
          </FormGroup.Help>
        </FormGroup>
      )}
    </>
  )
}

export function AddSourcePanel({
  open,
  onOpenChange,
  client,
  sources,
  availableDocumentSources = [],
  initial,
  brand,
  uploadsShared,
  fromPackageBuilder,
  onSharePoint,
  sharePoint,
  onClaudeEnterprise,
  claudeEnterprise,
  onGoogleDrive,
  googleDrive,
  onConfluence,
  confluenceService,
}: AddSourcePanelProps) {
  const queryClient = useQueryClient()
  const [choice, setChoice] = useState<Choice>(initial)
  const [connectionMethod, setConnectionMethod] = useState<ConnectionMethod | ''>('')
  const [documentDraft, setDocumentDraft] = useState(emptyDocumentDraft)
  const [validateDraft, setValidateDraft] = useState(false)
  const [savedDocument, setSavedDocument] = useState<string | null>(null)
  const documentKinds = fromPackageBuilder ? [] : availableDocumentSources.filter(isDocumentSource)
  const driveReaders = documentKinds.includes(CONNECTION_METHODS.google_drive.documentKind)
  const sharePointReaders = documentKinds.includes(CONNECTION_METHODS.sharepoint.documentKind)
  const confluenceReaders = documentKinds.includes(CONNECTION_METHODS.confluence.documentKind)
  const nativeConfluence = !fromPackageBuilder && confluenceService
  const providerMethods =
    choice === 'google_drive' || choice === 'sharepoint' || choice === 'confluence'
      ? CONNECTION_METHODS[choice]
      : undefined
  const nativeProvider =
    (choice === 'sharepoint' && sharePoint) ||
    (choice === 'google_drive' && googleDrive) ||
    (choice === 'confluence' && nativeConfluence)
  const readerKind =
    providerMethods && documentKinds.includes(providerMethods.documentKind)
      ? providerMethods.documentKind
      : undefined
  const methodPicker = nativeProvider && readerKind ? providerMethods : undefined
  const documentKind =
    readerKind && (!methodPicker || connectionMethod === 'reader')
      ? readerKind
      : !providerMethods && isDocumentSource(choice) && documentKinds.includes(choice)
        ? choice
        : undefined
  const destinations = useQuery({
    queryKey: ['admin-data-sources', 'document-destinations'],
    queryFn: client.documentDestinations,
    select: documentDraftDestinationOptions,
    enabled: open && !!documentKind,
  })
  const sharePointFolders = useSharePointFolders(
    client,
    documentDraft.fields.sharepoint_connection_id ?? '',
    open && documentKind === 'sharepoint_documents',
  )
  const [form, setForm] = useState<KeboolaForm>(EMPTY_KEBOOLA_FORM)
  const [savedId, setSavedId] = useState<string | null>(null)
  const [failure, setFailure] = useState<ConnectError | null>(null)
  const [connected, setConnected] = useState<Connected | null>(null)
  const [renameError, setRenameError] = useState<string | null>(null)
  const [discardError, setDiscardError] = useState<string | null>(null)
  const [picks, setPicks] = useState<Map<string, TablePick>>(new Map())
  const [registered, setRegistered] = useState<Registered | null>(null)
  const [earlier, setEarlier] = useState<Registered>(NOTHING_REGISTERED)
  const [done, setDone] = useState<Map<string, Settled>>(new Map())
  const [board, setBoard] = useState<Board | null>(null)
  const [trays, setTrays] = useState<Tray[]>([])
  const [assign, setAssign] = useState<Record<string, string>>({})
  const [committedKeys, setCommittedKeys] = useState<ReadonlySet<string>>(new Set())
  const [bundled, setBundled] = useState<Bundled | null>(null)
  const [shares, setShares] = useState<Shares>({})
  const [shareErrors, setShareErrors] = useState<FailedGrant[]>([])
  const [existingChoice, setExistingChoice] = useState('')
  const committed = useRef(new Map<string, { id: string; name: string }>())
  const trayCounter = useRef(0)
  const generation = useRef(0)
  const [boardVersion, setBoardVersion] = useState(0)
  const [bqMode, setBqMode] = useState<EnforcementMode | null>(null)
  const [bqProject, setBqProject] = useState('')
  const [bqRows, setBqRows] = useState<readonly BqRow[]>(EMPTY_BQ_ROWS)
  const [bqWiden, setBqWiden] = useState<string[] | null>(null)
  const [bqConfirmWiden, setBqConfirmWiden] = useState(false)
  const bqRowCounter = useRef(EMPTY_BQ_ROWS.length)
  const [sfForm, setSfForm] = useState<SfForm>(EMPTY_SF_FORM)
  const [sfSeeded, setSfSeeded] = useState(false)
  const [sfSaved, setSfSaved] = useState(false)
  const [sfRefusal, setSfRefusal] = useState<SfRefusal | null>(null)
  const [sfConfirm, setSfConfirm] = useState<Confirmations>(NO_CONFIRMATIONS)
  const [sfPicks, setSfPicks] = useState<Map<string, SfPick>>(new Map())
  const [sfRows, setSfRows] = useState<readonly SfRow[]>(EMPTY_SF_ROWS)
  const [sfSemanticNote, setSfSemanticNote] = useState<SemanticNote | null>(null)
  const sfRowCounter = useRef(EMPTY_SF_ROWS.length)
  const [dbxForm, setDbxForm] = useState<DbxForm>(EMPTY_DBX_FORM)
  const [dbxSeeded, setDbxSeeded] = useState(false)
  const [dbxConnId, setDbxConnId] = useState<string | null>(null)
  const [dbxWait, setDbxWait] = useState<string | null>(null)
  const [dbxRefusal, setDbxRefusal] = useState<SfRefusal | null>(null)
  const [dbxConfirm, setDbxConfirm] = useState<Confirmations>(NO_CONFIRMATIONS)
  const [dbxRows, setDbxRows] = useState<readonly DbxRow[]>(EMPTY_DBX_ROWS)
  const [dbxSemanticNote, setDbxSemanticNote] = useState<SemanticNote | null>(null)
  const dbxRowCounter = useRef(EMPTY_DBX_ROWS.length)

  const [wasOpen, setWasOpen] = useState(open)
  if (open !== wasOpen) {
    setWasOpen(open)
    if (open) {
      setChoice(initial)
      setConnectionMethod('')
      setForm(EMPTY_KEBOOLA_FORM)
      setDocumentDraft(emptyDocumentDraft)
      setValidateDraft(false)
      setSavedDocument(null)
      setSavedId(null)
      setFailure(null)
      setConnected(null)
      setRenameError(null)
      setDiscardError(null)
      setPicks(new Map())
      setRegistered(null)
      setEarlier(NOTHING_REGISTERED)
      setBqMode(null)
      setBqProject('')
      setBqRows(EMPTY_BQ_ROWS)
      setBqWiden(null)
      setBqConfirmWiden(false)
      setSfForm(EMPTY_SF_FORM)
      setSfSeeded(false)
      setSfSaved(false)
      setSfRefusal(null)
      setSfConfirm(NO_CONFIRMATIONS)
      setSfPicks(new Map())
      setSfRows(EMPTY_SF_ROWS)
      setSfSemanticNote(null)
      setDbxForm(EMPTY_DBX_FORM)
      setDbxSeeded(false)
      setDbxConnId(null)
      setDbxWait(null)
      setDbxRefusal(null)
      setDbxConfirm(NO_CONFIRMATIONS)
      setDbxRows(EMPTY_DBX_ROWS)
      setDbxSemanticNote(null)
      startOver()
    }
  }

  function startOver() {
    generation.current += 1
    setDone(new Map())
    setBoard(null)
    setTrays([])
    setAssign({})
    setCommittedKeys(new Set())
    setBundled(null)
    setShares({})
    setShareErrors([])
    setExistingChoice('')
    committed.current = new Map()
  }

  const projects = useQuery({
    queryKey: ['admin-data-sources', 'keboola-connections'],
    queryFn: () => client.connections('keboola'),
    enabled: open,
  })
  const bqConnections = useQuery({
    queryKey: ['admin-data-sources', 'bigquery-connections'],
    queryFn: () => client.connections('bigquery'),
    enabled: open && choice === 'bigquery',
  })
  const bqSecrets = useQuery({
    queryKey: ['admin-data-sources', 'secrets'],
    queryFn: client.secrets,
    enabled: open && choice === 'bigquery',
  })
  const sfConnections = useQuery({
    queryKey: ['admin-data-sources', 'snowflake-connections'],
    queryFn: () => client.connections('snowflake'),
    enabled: open && choice === 'snowflake',
  })
  const sfConnection = defaultConnection(sfConnections.data ?? [])
  const dbxConnections = useQuery({
    queryKey: ['admin-data-sources', 'databricks-connections'],
    queryFn: () => client.connections('databricks'),
    enabled: open && choice === 'databricks',
  })
  const dbxConnection = defaultConnection(dbxConnections.data ?? [])
  if (!dbxConnections.isFetching && dbxConnections.data !== undefined && !dbxSeeded) {
    setDbxSeeded(true)
    setDbxForm(dbxFormFrom(dbxConnection))
  }
  if (!sfConnections.isFetching && sfConnections.data !== undefined && !sfSeeded) {
    setSfSeeded(true)
    setSfForm(sfFormFrom(sfConnection))
  }
  const sfListingOptions = {
    queryKey: ['admin-data-sources', 'snowflake-tables'] as const,
    queryFn: () => client.sourceTables('snowflake'),
    staleTime: 60_000,
    retry: false,
  }
  const sfListing = useQuery({ ...sfListingOptions, enabled: open && sfSaved })
  const sfListingNow = () => queryClient.fetchQuery(sfListingOptions)
  const bqConnection = defaultConnection(bqConnections.data ?? [])
  const bqModeShown = bqMode ?? connectionMode(bqConnection)
  const rows = projects.data ?? []
  const browsable = rows.filter((c) => c.has_secret || Boolean(c.token_env?.trim()))
  const tokenless = rows.length - browsable.length
  const chosenProject = projectId(choice)
  const connectionId = chosenProject ?? connected?.id ?? null

  const listingKey = ['admin-data-sources', 'tables', connectionId] as const
  const listingOptions = {
    queryKey: listingKey,
    queryFn: () => client.tables(connectionId ?? ''),
    staleTime: 60_000,
  }
  const listing = () => queryClient.fetchQuery(listingOptions)
  const cachedListing = useQuery({ ...listingOptions, enabled: open && connectionId !== null }).data

  const load = async (trail: readonly TreeNode[]): Promise<TreeNode[]> => {
    const data = await listing()
    const bucket = trail[0]
    return bucket ? tableNodes(data, bucket.id) : bucketNodes(data)
  }

  const toggle = async (pick: TreePick, on: boolean) => {
    const data = await listing()
    if (isBucketKey(pick.node.id)) {
      setPicks((current) => toggleBucket(data, pick.node.id, current, on))
      return
    }
    const chosen = on ? pickFor(data, pick.node.id) : undefined
    setPicks((current) => {
      const next = new Map(current)
      if (chosen) next.set(chosen.key, chosen)
      else next.delete(pick.node.id)
      return next
    })
  }

  const updatePick = (key: string, patch: Partial<TablePick>) =>
    setPicks((current) => {
      const existing = current.get(key)
      if (!existing) return current
      return new Map(current).set(key, { ...existing, ...patch })
    })

  const rowExtra = (pick: TreePick, checked: boolean): ReactNode => {
    const entry = checked ? picks.get(pick.node.id) : undefined
    if (!entry) return null
    return (
      <>
        {(entry.taken || !passesRegisterCheck(entry.label)) && (
          <TextInput
            aria-label={`Table name for ${entry.label}`}
            value={entry.name}
            onValueChange={(name) => updatePick(entry.key, { name })}
            autoComplete="off"
            spellCheck={false}
          />
        )}
        <Select
          aria-label={`How ${entry.label} is queried`}
          items={QUERY_MODES.map((m) => ({ value: m.value, label: m.label }))}
          value={entry.mode}
          onValueChange={(mode: string) => updatePick(entry.key, { mode: mode as QueryMode })}
        />
      </>
    )
  }

  const connect = async (): Promise<string | null> => {
    const invalid = checkKeboolaForm(form)
    if (invalid) return invalid
    setFailure(null)
    try {
      const result = await connectKeboola(client, form, savedId)
      queryClient.removeQueries({ queryKey: ['admin-data-sources', 'tables', result.id] })
      setSavedId(result.id)
      setConnected(result)
      setPicks(new Map())
      setEarlier(NOTHING_REGISTERED)
      startOver()
      return null
    } catch (error) {
      if (error instanceof ConnectError) {
        if (error.connectionId) setSavedId(error.connectionId)
        setFailure(error)
        return error.message
      }
      return detailOf(error)
    }
  }

  const discard = async () => {
    if (!savedId) return
    setDiscardError(null)
    try {
      await client.deleteConnection(savedId)
    } catch (error) {
      setDiscardError(
        `Could not discard the connection: ${detailOf(error)}. Delete it from its card on this page instead.`,
      )
      return
    }
    void queryClient.invalidateQueries({ queryKey: ['admin-data-sources'] })
    onOpenChange(false)
  }

  const adoptName = async () => {
    if (!connected?.detectedName) return
    setRenameError(null)
    try {
      await client.updateConnection(connected.id, { name: connected.detectedName })
      setConnected({ id: connected.id, name: connected.detectedName })
    } catch (error) {
      setRenameError(`Could not rename the connection: ${detailOf(error)}`)
    }
  }

  const hasEarlier = earlier.ok.length + earlier.already.length > 0
  const pending = [...picks.values()].filter((p) => !done.has(p.key))

  const applyBoard = (next: Board) => {
    setBoardVersion((v) => v + 1)
    setBoard(next)
    setTrays(next.trays)
    setAssign(next.assign)
  }

  const enterBundle = (settled: ReadonlyMap<string, Settled>) => {
    const tables = [...settled.values()].map((d) => d.table)
    if (board && board.tables.length === tables.length) return
    applyBoard({
      trays,
      tables,
      assign: Object.fromEntries(tables.map((t) => [t.id, assign[t.id] ?? LEAVE_OUT])),
    })
  }

  const nothingNew = (empty: string): string | null => {
    if (!hasEarlier) return empty
    setRegistered(earlier)
    enterBundle(done)
    return null
  }

  const registerItems = async (
    items: readonly RegisterItem[],
    onTaken: (taken: RegisterItem[]) => string,
  ): Promise<string | null> => {
    const outcome: Registered = {
      ok: [...earlier.ok],
      already: [...earlier.already],
      failed: [],
      unqueryable: [...earlier.unqueryable],
      syncError: earlier.syncError,
    }
    const fresh: string[] = []
    const settled = new Map(done)
    const taken: RegisterItem[] = []
    let registry: RegistryRow[] | null = null
    const settle = (item: RegisterItem, id: string) =>
      settled.set(item.key, { table: { id, bucket: item.bucket }, label: item.name })
    for (const item of items) {
      try {
        const row = await client.register(item.body)
        const unbuilt =
          row.status === 'rebuild_failed'
            ? rebuildError(row)
            : row.status === 'registered_unverified'
              ? (row.message ??
                'No working connection is configured for this source yet. Set one up before anything syncs.')
              : null
        if (unbuilt) outcome.unqueryable.push({ name: item.name, error: unbuilt })
        for (const warning of responseWarnings(row)) toast(warning, 'warning')
        fresh.push(row.id)
        settle(item, row.id)
      } catch (error) {
        if (!(error instanceof ApiError && error.status === 409)) {
          outcome.failed.push({ name: item.name, error: detailOf(error) })
          continue
        }
        registry ??= await client.registry().catch(() => [])
        const existing = registry.find((r) => r.id === registryId(item.name))
        if (existing && item.matches(existing)) {
          outcome.already.push(item.name)
          settle(item, existing.id)
        } else taken.push(item)
      }
    }
    void queryClient.invalidateQueries({ queryKey: ['admin-data-sources'] })
    setDone(settled)
    outcome.ok.push(...fresh)
    if (fresh.length > 0)
      outcome.syncError =
        (await client.sync(fresh).then(
          () => null,
          (error: unknown) => detailOf(error),
        )) ?? outcome.syncError
    setEarlier(outcome)
    if (taken.length > 0) return onTaken(taken)
    if (outcome.ok.length === 0 && outcome.already.length === 0)
      return `No table was registered. ${outcome.failed.map((f) => `${f.name}: ${f.error}`).join(' · ')}`
    setRegistered(outcome)
    enterBundle(settled)
    return null
  }

  const registerKeboola = async (): Promise<string | null> => {
    if (!connectionId) return 'Connect a project first.'
    if (pending.length === 0) return nothingNew('Select at least one table.')
    const unnamed = pending.find((p) => !passesRegisterCheck(p.name))
    if (unnamed)
      return `“${unnamed.name || unnamed.table}” is not a valid table name — use lowercase letters, digits and underscores, starting with a letter.`
    return registerItems(
      pending.map((pick) => ({
        key: pick.key,
        name: pick.name,
        bucket: pick.bucket,
        body: registerBody(pick, connectionId),
        matches: (row) =>
          row.connection_id === connectionId &&
          row.bucket === pick.bucket &&
          row.source_table === pick.table,
      })),
      (taken) => {
        setPicks((current) => {
          const next = new Map<string, TablePick>()
          for (const [key, pick] of current)
            next.set(key, { ...pick, taken: taken.some((t) => t.key === key) })
          return next
        })
        const one = taken.length === 1
        return takenText(
          taken,
          `Give ${one ? 'it' : 'them'} a different name in the list, then register again, or untick ${one ? 'it' : 'them'} to continue with the tables already registered.`,
        )
      },
    )
  }

  const bqCheck = checkBqRows(bqRows)
  const bqPending = bqCheck.ready.filter((r) => !done.has(bqRowKey(r)))

  const registerBigQuery = async (): Promise<string | null> => {
    if (bqCheck.problem) return bqCheck.problem
    if (bqPending.length === 0) return nothingNew('Fill in at least one dataset and table.')
    return registerItems(
      bqPending.map((r) => ({
        key: bqRowKey(r),
        name: r.table.trim(),
        bucket: r.dataset.trim(),
        body: bqRegisterBody(r),
        matches: (row) =>
          row.source_type === 'bigquery' &&
          row.bucket === r.dataset.trim() &&
          row.source_table === r.table.trim(),
      })),
      (taken) =>
        takenText(
          taken,
          `Register ${pluralWord(taken.length, 'it', 'them')} from Tables with another name, or remove the row.`,
        ),
    )
  }

  const sfCheck = checkSfRows(sfPicks, sfRows)
  const sfPending = sfCheck.ready.filter((p) => !done.has(p.key))

  const registerSnowflake = async (): Promise<string | null> => {
    if (sfCheck.problem) return sfCheck.problem
    if (sfPending.length === 0)
      return nothingNew('Pick at least one table above, or fill in a schema and table row.')
    return registerItems(
      sfPending.map((pick) => ({
        key: pick.key,
        name: sfTableName(pick.schema, pick.table),
        bucket: pick.schema,
        body: sfRegisterBody(pick),
        matches: (row) =>
          row.source_type === 'snowflake' &&
          row.bucket === pick.schema &&
          row.source_table === pick.table,
      })),
      (taken) =>
        takenText(
          taken,
          `Register ${pluralWord(taken.length, 'it', 'them')} from Tables with another name, or leave ${pluralWord(taken.length, 'it', 'them')} out.`,
        ),
    )
  }

  const dbxCheck = checkDbxRows(dbxRows)
  const dbxPending = dbxCheck.ready.filter((r) => !done.has(dbxRowKey(r)))

  const registerDatabricks = async (): Promise<string | null> => {
    if (dbxCheck.problem) return dbxCheck.problem
    if (dbxPending.length === 0) return nothingNew('Fill in at least one schema and table row.')
    const connId = dbxConnId ?? dbxConnection?.id ?? null
    return registerItems(
      dbxPending.map((r) => ({
        key: dbxRowKey(r),
        name: dbxTableName(r.schema.trim(), r.table.trim()),
        bucket: r.schema.trim(),
        body: dbxRegisterBody(r, connId),
        matches: (row) =>
          row.source_type === 'databricks' &&
          row.bucket === r.schema.trim() &&
          row.source_table === r.table.trim() &&
          (!connId || row.connection_id === connId),
      })),
      (taken) =>
        takenText(
          taken,
          `Register ${pluralWord(taken.length, 'it', 'them')} from Tables with another name, or remove the row.`,
        ),
    )
  }

  const register =
    choice === 'bigquery'
      ? registerBigQuery
      : choice === 'snowflake'
        ? registerSnowflake
        : choice === 'databricks'
          ? registerDatabricks
          : registerKeboola
  const newCount =
    choice === 'bigquery'
      ? bqPending.length
      : choice === 'snowflake'
        ? sfPending.length
        : choice === 'databricks'
          ? dbxPending.length
          : pending.length

  const saveDatabricksStep = async (): Promise<string | null> => {
    if (!dbxSeeded && !dbxConnections.isError)
      return 'Still loading the Databricks connection — try again in a moment.'
    const invalid = checkDbxForm(dbxForm, dbxConnection)
    if (invalid) return invalid
    const run = generation.current
    let saved
    try {
      saved = await saveDatabricks(client, dbxForm, dbxConnection, dbxConfirm, dbxConnId)
    } catch (error) {
      await queryClient.invalidateQueries({
        queryKey: ['admin-data-sources', 'databricks-connections'],
      })
      if (error instanceof ConnectionSaveError) {
        setDbxRefusal(error.refusal)
        if (error.connectionId) setDbxConnId(error.connectionId)
        return error.refusal
          ? `${error.refusal.kind === 'repoint' ? 'This change repoints registered tables' : 'This change widens access'}. Tick the confirmation to save it, or change the settings back.`
          : error.message
      }
      return detailOf(error)
    }
    if (run !== generation.current) return null
    setDbxRefusal(null)
    setDbxConfirm(NO_CONFIRMATIONS)
    setDbxForm((current) => ({ ...current, token: '' }))
    setDbxConnId(saved.id)
    setDbxWait(saved.waitNote)
    void queryClient.invalidateQueries({ queryKey: ['admin-data-sources'] })
    setDbxSemanticNote(null)
    if (dbxForm.semantic)
      void connectSemantic(
        client.semantic,
        'databricks_metric_views',
        'Databricks semantics',
        saved.id,
      ).then((note) => {
        if (run === generation.current) setDbxSemanticNote(note)
      })
    return null
  }

  const saveSnowflakeStep = async (): Promise<string | null> => {
    if (!sfSeeded && !sfConnections.isError)
      return 'Still loading the Snowflake connection — try again in a moment.'
    const invalid = checkSfForm(sfForm, sfConnection)
    if (invalid) return invalid
    const run = generation.current
    let id: string
    try {
      id = await saveSnowflake(client, sfForm, sfConnection, sfConfirm)
    } catch (error) {
      await queryClient.invalidateQueries({
        queryKey: ['admin-data-sources', 'snowflake-connections'],
      })
      if (error instanceof ConnectionSaveError) {
        setSfRefusal(error.refusal)
        return error.refusal
          ? `${error.refusal.kind === 'repoint' ? 'This change repoints registered tables' : 'This change widens access'}. Tick the confirmation to save it, or change the settings back.`
          : error.message
      }
      return detailOf(error)
    }
    if (run !== generation.current) return null
    setSfRefusal(null)
    setSfConfirm(NO_CONFIRMATIONS)
    setSfForm((current) => ({ ...current, password: '', privateKey: '', passphrase: '' }))
    setSfSaved(true)
    queryClient.removeQueries({ queryKey: ['admin-data-sources', 'snowflake-tables'] })
    void queryClient.invalidateQueries({ queryKey: ['admin-data-sources'] })
    setSfSemanticNote(null)
    if (sfForm.semantic)
      void connectSemantic(client.semantic, 'snowflake_semantic', 'Snowflake semantics', id).then(
        (note) => {
          if (run === generation.current) setSfSemanticNote(note)
        },
      )
    return null
  }

  const sfLoad = async (trail: readonly TreeNode[]): Promise<TreeNode[]> => {
    const data = await sfListingNow()
    const schema = trail[0]
    return schema ? sfTableNodes(data, schema.id) : schemaNodes(data)
  }

  const sfToggle = async (pick: TreePick, on: boolean) => {
    const data = await sfListingNow()
    if (isSchemaKey(pick.node.id)) {
      setSfPicks((current) => toggleSchema(data, pick.node.id, current, on))
      return
    }
    const chosen = on ? sfPickFor(data, pick.node.id) : undefined
    setSfPicks((current) => {
      const next = new Map(current)
      if (chosen) next.set(chosen.key, chosen)
      else next.delete(pick.node.id)
      return next
    })
  }

  const sfRowExtra = (pick: TreePick, checked: boolean): ReactNode => {
    const entry = checked ? sfPicks.get(pick.node.id) : undefined
    if (!entry) return null
    return (
      <Select
        aria-label={`How ${entry.table} is queried`}
        items={SF_MODES.map((m) => ({ value: m.value, label: m.label }))}
        value={entry.mode}
        onValueChange={(mode: string) =>
          setSfPicks((current) =>
            new Map(current).set(entry.key, { ...entry, mode: mode as SfMode }),
          )
        }
      />
    )
  }

  const saveBigQuery = async (): Promise<string | null> => {
    if (bqConnections.isError)
      return 'Could not load the BigQuery connection, so the mode cannot be checked or saved. Close the wizard and try again.'
    if (bqConnections.isPending)
      return 'Still loading the BigQuery connection — try again in a moment.'
    const save = planBigQuerySave(bqConnection, bqModeShown, bqProject)
    if (save.kind === 'refuse') return save.message
    if (save.kind === 'none') return null
    try {
      if (save.kind === 'update')
        await client.updateConnection(
          save.id,
          { enforcement_mode: save.mode },
          { widen: bqConfirmWiden },
        )
      else
        await client.createDefaultConnection(
          'bigquery',
          'BigQuery',
          { project: save.project, enforcement_mode: save.mode },
          { widen: bqConfirmWiden },
        )
    } catch (error) {
      const tables = widenTables(error)
      if (tables) {
        setBqWiden(tables)
        return 'This change widens BigQuery access. Tick “Yes, widen access” to save it, or switch the mode back.'
      }
      return refusalText(error, 'Saving the BigQuery connection failed.')
    }
    setBqWiden(null)
    setBqConfirmWiden(false)
    setBqMode(null)
    await queryClient.invalidateQueries({ queryKey: ['admin-data-sources'] })
    return null
  }

  const packagesQuery = useQuery({
    queryKey: ['admin-data-sources', 'packages'],
    queryFn: client.packages,
    enabled: open && board !== null,
  })
  const groupsKey = ['admin-data-sources', 'groups'] as const
  const groupsQuery = useQuery({
    queryKey: groupsKey,
    queryFn: client.groups,
    enabled: open && (bundled?.created.length ?? 0) > 0,
  })

  const plan = board ? planOf(trays, board.tables, assign) : null
  const labels = new Map([...done.values()].map((d) => [d.table.id, d.label]))

  const nextTrayKey = () => `new-${++trayCounter.current}`

  const bundle = async (): Promise<string | null> => {
    if (!plan) return 'Register tables first.'
    const problem = unnamedProblem(plan)
    if (problem) return problem
    const run = generation.current
    const packages =
      plan.trays.length === 0
        ? (packagesQuery.data ?? [])
        : await queryClient
            .fetchQuery({
              queryKey: ['admin-data-sources', 'packages'],
              queryFn: client.packages,
              staleTime: 0,
            })
            .catch(() => packagesQuery.data ?? [])
    if (run !== generation.current) return null
    const outcome = await commitBundle(client, plan, packages, committed.current)
    if (run !== generation.current) return null
    setCommittedKeys(new Set(committed.current.keys()))
    void queryClient.invalidateQueries({ queryKey: ['admin-data-sources'] })
    if (outcome.error) return outcome.error
    setBundled(outcome.bundled)
    return null
  }

  const share = async (): Promise<string | null> => {
    const failed = bundled ? await writeGrants(client, bundled.created, shares) : []
    setShareErrors(failed)
    void queryClient.invalidateQueries({ queryKey: ['admin-data-sources'] })
    return null
  }

  const createGroup = async (name: string): Promise<string | null> => {
    let group
    try {
      group = await client.createGroup(name)
    } catch (error) {
      return `Could not create the group: ${detailOf(error)}`
    }
    const only = bundled?.created.length === 1 ? bundled.created[0] : undefined
    if (only)
      setShares((current) => ({
        ...current,
        [only.id]: { ...current[only.id], [group.id]: 'available' },
      }))
    await queryClient.invalidateQueries({ queryKey: groupsKey })
    return null
  }

  const projectName = connected?.name ?? rows.find((c) => c.id === chosenProject)?.name ?? ''

  const sourceItems = [
    {
      value: 'keboola' as Choice,
      title: browsable.length > 0 ? 'Connect a new Keboola project' : 'Keboola project',
      description: 'Buckets & tables, synced copies or live',
      leading: <ProviderMark name="Keboola" type="keboola" />,
    },
    ...browsable.map((c) => ({
      value: projectChoice(c.id),
      title: `Add tables from ${c.name}`,
      description: `Keboola · ${tablesCount(sources.find((s) => s.id === c.id))}`,
      leading: <ProviderMark name={c.name} type="keboola" />,
      searchText: c.name,
    })),
    {
      value: 'bigquery' as Choice,
      title: 'BigQuery',
      description: 'Live queries, no copy',
      leading: <ProviderMark name="BigQuery" type="bigquery" />,
    },
    {
      value: 'snowflake' as Choice,
      title: 'Snowflake',
      description: 'Live or saved queries, SQL warehouse',
      leading: <ProviderMark name="Snowflake" type="snowflake" />,
    },
    {
      value: 'databricks' as Choice,
      title: 'Databricks',
      description: 'Saved queries · Unity Catalog',
      leading: <ProviderMark name="Databricks" type="databricks" />,
    },
    ...(sharePoint || sharePointReaders
      ? [
          {
            value: 'sharepoint' as Choice,
            title: 'SharePoint',
            description: sharePointReaders
              ? sharePoint
                ? 'Files from sites, libraries or folders, as a Microsoft Entra app or as each reader’s Microsoft account'
                : CONNECTION_METHODS.sharepoint.items[1].description
              : CONNECTION_METHODS.sharepoint.items[0].description,
            leading: <ProviderMark name="SharePoint" type="sharepoint" />,
          },
        ]
      : []),
    ...(nativeConfluence || confluenceReaders
      ? [
          {
            value: 'confluence' as Choice,
            title: 'Confluence Cloud',
            description: confluenceReaders
              ? nativeConfluence
                ? 'Pages from selected spaces, as a service account or as each reader’s Atlassian account'
                : CONNECTION_METHODS.confluence.items[1].description
              : CONNECTION_METHODS.confluence.items[0].description,
            leading: <ProviderMark name="Confluence Cloud" type="confluence" />,
          },
        ]
      : []),
    ...documentKinds
      .filter((kind) => kind === 'domino')
      .map((kind) => ({
        value: kind,
        title: DOCUMENT_SOURCES[kind].name,
        description: DOCUMENT_SOURCES[kind].description,
        leading: <ProviderMark name={DOCUMENT_SOURCES[kind].name} type={kind} />,
      })),
    ...(claudeEnterprise
      ? [
          {
            value: 'claude_enterprise' as Choice,
            title: 'Claude Enterprise',
            description: 'Token usage and activity per person',
            leading: <ProviderMark name="Claude Enterprise" type="claude_enterprise" />,
            detail: (
              <p>
                Reads usage from the Claude Enterprise Analytics API, never prompt content. Continue
                to connect the key and create a data package where each person sees only their own
                rows.
              </p>
            ),
          },
        ]
      : []),
    ...(googleDrive || driveReaders
      ? [
          {
            value: 'google_drive' as Choice,
            title: 'Google Drive',
            description: driveReaders
              ? googleDrive
                ? 'Documents from Drive, as a service account or as each reader’s Google account'
                : CONNECTION_METHODS.google_drive.items[1].description
              : CONNECTION_METHODS.google_drive.items[0].description,
            leading: <ProviderMark name="Google Drive" type="google_drive" />,
          },
        ]
      : []),
    {
      value: 'csv' as Choice,
      title: 'CSV / files',
      description: 'Upload a file, nothing to connect',
      leading: <ProviderMark name="Files" type="local" />,
      detail: <GuideCsv brand={brand} uploadsShared={uploadsShared} />,
    },
    {
      value: 'jira' as Choice,
      title: 'Jira',
      description: 'Real-time via webhooks',
      leading: <ProviderMark name="Jira" type="jira" />,
      detail: <GuideJira />,
    },
  ]

  const sourceStep: PanelStep = {
    label: 'Source',
    body: (
      <>
        <ChoiceList
          label="Source"
          items={sourceItems}
          describe="always"
          value={choice}
          onChange={(next) => {
            if (next !== choice) {
              setConnectionMethod('')
              setDocumentDraft(emptyDocumentDraft)
              setValidateDraft(false)
              setSavedDocument(null)
            }
            setChoice(next)
            setPicks(new Map())
            setEarlier(NOTHING_REGISTERED)
            startOver()
          }}
        />
        {projects.isPending && (
          <StateView state="loading" message="Loading your Keboola projects…" />
        )}
        {projects.isError && (
          <Note tone="warn">
            Could not load your Keboola projects, so adding tables to one is not offered right now.
          </Note>
        )}
        {tokenless > 0 && (
          <Note tone="neutral">
            {browsable.length === 0
              ? `${tokenless === 1 ? 'A Keboola project is' : `${tokenless} Keboola projects are`} registered but no token is stored, so their tables cannot be listed. Add a token on the source first.`
              : `${tokenless} other Keboola ${pluralWord(tokenless, 'project still needs', 'projects still need')} a token.`}
          </Note>
        )}
      </>
    ),
    ...(choice === 'csv' ? { submitLabel: 'Upload a file' } : {}),
    ...(nativeProvider || choice === 'claude_enterprise' ? { submitLabel: 'Continue' } : {}),
  }

  const connectStep: PanelStep = {
    label: 'Connect',
    body: (
      <>
        <KeboolaFields value={form} onChange={setForm} brand={brand} />
        {failure?.connectionId && (
          <Note tone="neutral" action={{ label: 'Discard it', onClick: () => void discard() }}>
            The connection was saved — fix the URL or token above and retry; it is reused, not
            duplicated. Cancel keeps it on the Sources page.
            {failure.raw ? ` Technical details: ${failure.raw}` : ''}
          </Note>
        )}
        {discardError && <Note tone="danger">{discardError}</Note>}
      </>
    ),
    submitLabel: 'Connect & validate',
    busyLabel: 'Connecting…',
    validate: connect,
  }

  const banner = connected ? (
    <>
      <Note
        tone="neutral"
        action={
          connected.detectedName
            ? { label: 'Use this name instead', onClick: () => void adoptName() }
            : undefined
        }
      >
        {connected.detectedName
          ? `Connected as “${connected.name}”. Keboola reports this project as “${connected.detectedName}”.`
          : `Connected — ${connected.name}.`}
      </Note>
      {renameError && <Note tone="warn">{renameError}</Note>}
      {connected.semanticNote && (
        <Note tone={connected.semanticNote.tone}>{connected.semanticNote.text}</Note>
      )}
    </>
  ) : chosenProject ? (
    <Note tone="neutral">{`Adding tables from “${projectName}”.`}</Note>
  ) : null

  const scopeNote =
    cachedListing?.scope === 'token_buckets' ? (
      <Note tone="neutral">
        Bucket-scoped token — showing only the buckets this token can read.
      </Note>
    ) : null

  const tablesStep: PanelStep = {
    label: 'Tables',
    body:
      choice === 'databricks' ? (
        <DatabricksTablesBody
          rows={dbxRows}
          waitNote={dbxWait}
          semanticNote={dbxSemanticNote}
          newRowKey={() => `dbx-row-${++dbxRowCounter.current}`}
          onRows={setDbxRows}
        />
      ) : choice === 'snowflake' ? (
        <SnowflakeTablesBody
          listing={sfListing}
          semanticNote={sfSemanticNote}
          load={sfLoad}
          search={async (term, within) => searchSfTables(await sfListingNow(), term, within)}
          selected={sfSelectedKeys(sfListing.data, sfPicks)}
          onToggle={sfToggle}
          rowExtra={sfRowExtra}
          rows={sfRows}
          newRowKey={() => `sf-row-${++sfRowCounter.current}`}
          onRows={setSfRows}
        />
      ) : choice === 'bigquery' ? (
        <BigQueryTablesBody
          rows={bqRows}
          registered={new Set(bqCheck.ready.filter((r) => done.has(bqRowKey(r))).map(bqRowKey))}
          newRowKey={() => `bq-row-${++bqRowCounter.current}`}
          onRows={setBqRows}
        />
      ) : (
        <>
          {banner}
          {scopeNote}
          {connectionId ? (
            <TreePicker
              key={connectionId}
              label="Tables to register"
              rootLabel="Buckets"
              noun={{ one: 'table', other: 'tables' }}
              load={load}
              search={{
                modes: [{ value: 'name', label: 'Name' }],
                minLength: 1,
                run: async (term, _mode, trail) => ({
                  matches: searchTables(await listing(), term, trail[0]?.id),
                }),
              }}
              selected={selectedKeys(cachedListing, picks)}
              onToggle={toggle}
              rowExtra={rowExtra}
            />
          ) : (
            <StateView state="failed" message="Connect a project first." />
          )}
        </>
      ),
    ...(fromPackageBuilder
      ? {
          validate: () => (newCount > 0 || hasEarlier ? null : 'Select at least one table.'),
          alternative: { label: 'Register only', busyLabel: 'Registering…', run: register },
        }
      : {
          submitLabel:
            newCount === 0
              ? hasEarlier
                ? 'Continue'
                : 'Register & continue'
              : `Register ${pluralize(newCount, 'table')} & continue`,
          busyLabel: 'Registering…',
          validate: register,
          alternative: {
            label: 'Register only & finish',
            busyLabel: 'Registering…',
            run: register,
          },
        }),
  }

  const seed = (kind: Seed) => {
    const tables = board?.tables ?? []
    setExistingChoice('')
    if (kind === 'none') applyBoard(seedNone(tables))
    else if (kind === 'one')
      applyBoard(
        seedOne(
          tables,
          choice === 'bigquery'
            ? (bqConnection?.name ?? 'BigQuery')
            : choice === 'snowflake'
              ? 'Snowflake'
              : choice === 'databricks'
                ? 'Databricks'
                : projectName,
          nextTrayKey(),
        ),
      )
    else applyBoard(seedByBucket(tables, nextTrayKey))
  }

  const bundleStep: PanelStep = {
    label: 'Bundle',
    body: board ? (
      <BundleBody
        board={board}
        version={boardVersion}
        trays={trays}
        assign={assign}
        labels={labels}
        packages={packagesQuery}
        committed={committedKeys}
        newTrayKey={nextTrayKey}
        onSeed={seed}
        existingChoice={existingChoice}
        onSeedExisting={(id) => {
          setExistingChoice(id)
          applyBoard(seedExisting(board.tables, trays, id))
        }}
        onTrays={setTrays}
        onAssign={(next) => {
          setAssign(next)
          if (
            existingChoice &&
            Object.values(next).some((value) => value !== existingValue(existingChoice))
          )
            setExistingChoice('')
        }}
      />
    ) : (
      <StateView state="failed" message="Register tables first." />
    ),
    submitLabel: bundleLabel(plan),
    busyLabel: 'Creating packages…',
    validate: bundle,
    alternative: {
      label: 'Finish without packages',
      run: () => {
        setBundled(null)
        return null
      },
    },
  }

  const created = bundled?.created.length ?? 0
  const shareStep: PanelStep = {
    label: 'Share',
    body: (
      <ShareBody
        bundled={bundled}
        groups={groupsQuery}
        shares={shares}
        onShares={setShares}
        onCreateGroup={createGroup}
      />
    ),
    ...(created > 0
      ? {
          alternative: {
            label: 'Skip sharing',
            run: () => {
              setShares({})
              return null
            },
          },
        }
      : {}),
  }

  const bqConnectStep: PanelStep = {
    label: 'Connect',
    body: (
      <BigQueryConnectBody
        brand={brand}
        secrets={bqSecrets}
        connection={{ ...bqConnections, data: bqConnection }}
        mode={bqModeShown}
        onMode={(mode) => {
          setBqMode(mode)
          setBqWiden(null)
          setBqConfirmWiden(false)
        }}
        project={bqProject}
        onProject={setBqProject}
        widen={bqWiden}
        confirmWiden={bqConfirmWiden}
        onConfirmWiden={setBqConfirmWiden}
      />
    ),
    busyLabel: 'Saving…',
    validate: saveBigQuery,
  }

  const sfConnectStep: PanelStep = {
    label: 'Connect',
    body: (
      <SnowflakeConnectBody
        form={sfForm}
        onForm={(next) => {
          setSfForm(next)
          if (sfRefusal) {
            setSfRefusal(null)
            setSfConfirm(NO_CONFIRMATIONS)
          }
        }}
        connection={{
          ...sfConnections,
          isPending: !sfSeeded && !sfConnections.isError,
          data: sfConnection,
        }}
        refusal={sfRefusal}
        confirm={sfConfirm}
        onConfirm={setSfConfirm}
      />
    ),
    submitLabel: 'Save & continue',
    busyLabel: 'Saving…',
    validate: saveSnowflakeStep,
  }

  const dbxConnectStep: PanelStep = {
    label: 'Connect',
    body: (
      <DatabricksConnectBody
        form={dbxForm}
        onForm={(next) => {
          setDbxForm(next)
          if (dbxRefusal) {
            setDbxRefusal(null)
            setDbxConfirm(NO_CONFIRMATIONS)
          }
        }}
        connection={{
          ...dbxConnections,
          isPending: !dbxSeeded && !dbxConnections.isError,
          data: dbxConnection,
        }}
        refusal={dbxRefusal}
        confirm={dbxConfirm}
        onConfirm={setDbxConfirm}
      />
    ),
    submitLabel: 'Save & continue',
    busyLabel: 'Saving and testing…',
    validate: saveDatabricksStep,
  }

  const tableFlow =
    choice === 'keboola' ||
    choice === 'bigquery' ||
    choice === 'snowflake' ||
    choice === 'databricks' ||
    chosenProject !== null
  const packageSteps = fromPackageBuilder ? [] : [bundleStep, shareStep]
  const discardingReaderDraft =
    connectionMethod === 'native' &&
    (documentDraft.name !== '' ||
      documentDraft.collection_id !== '' ||
      Object.values(documentDraft.fields).some(Boolean))
  const methodStep: PanelStep | undefined = methodPicker
    ? {
        label: 'Connection method',
        submitLabel: discardingReaderDraft ? 'Discard draft and continue' : 'Continue',
        validate: () => (connectionMethod ? null : CHOOSE_CONNECTION_METHOD),
        clearsError: (message) => message === CHOOSE_CONNECTION_METHOD && connectionMethod !== '',
        body: (
          <ChoiceList
            label="Connection method"
            items={methodPicker.items}
            describe="always"
            value={connectionMethod}
            onChange={(next) => {
              if (next !== connectionMethod) setValidateDraft(false)
              setConnectionMethod(next)
            }}
          />
        ),
      }
    : undefined
  const draftErrors = documentKind
    ? documentDraftErrors(
        documentKind,
        documentDraft,
        destinations.isSuccess ? destinations.data : undefined,
      )
    : {}
  const hasDraftErrors = Object.keys(draftErrors).length > 0
  const documentStep: PanelStep | undefined = documentKind
    ? {
        label: 'Scope and destination',
        clearsError: (message) =>
          (message === 'Check the highlighted fields.' && !hasDraftErrors) ||
          (message === WAIT_FOR_DOCUMENT_DESTINATIONS && !destinations.isPending) ||
          (message === RELOAD_DOCUMENT_DESTINATIONS && !destinations.isError),
        body: (
          <DocumentSourceFields
            catalog={sharePointFolders}
            kind={documentKind}
            value={documentDraft}
            onChange={setDocumentDraft}
            collections={destinations.data ?? []}
            loading={destinations.isPending}
            failed={destinations.isError}
            errors={validateDraft ? draftErrors : {}}
            retry={() => void destinations.refetch()}
          />
        ),
      }
    : undefined
  const steps: PanelStep[] =
    methodStep || documentStep
      ? [sourceStep, ...(methodStep ? [methodStep] : []), ...(documentStep ? [documentStep] : [])]
      : choice === 'keboola'
        ? [sourceStep, connectStep, tablesStep, ...packageSteps]
        : choice === 'bigquery'
          ? [sourceStep, bqConnectStep, tablesStep, ...packageSteps]
          : choice === 'snowflake'
            ? [sourceStep, sfConnectStep, tablesStep, ...packageSteps]
            : choice === 'databricks'
              ? [sourceStep, dbxConnectStep, tablesStep, ...packageSteps]
              : chosenProject
                ? [
                    {
                      ...sourceStep,
                      validate: () => (projectName ? null : 'Pick a project to add tables from.'),
                    },
                    tablesStep,
                    ...packageSteps,
                  ]
                : [sourceStep]

  const finishLabel = documentKind
    ? 'Save draft'
    : tableFlow
      ? fromPackageBuilder
        ? 'Register & back to the package'
        : created > 0
          ? 'Share & finish'
          : 'Finish'
      : choice === 'csv'
        ? 'Upload a file'
        : nativeProvider || choice === 'claude_enterprise'
          ? 'Continue'
          : 'Close'

  const onFinish = (): Promise<string | null> | null => {
    if (documentKind) {
      if (destinations.isError) return Promise.resolve(RELOAD_DOCUMENT_DESTINATIONS)
      if (destinations.isPending) return Promise.resolve(WAIT_FOR_DOCUMENT_DESTINATIONS)
      setValidateDraft(true)
      if (hasDraftErrors) return Promise.resolve('Check the highlighted fields.')
      if (documentKind === 'sharepoint_documents') {
        const { connections, scopes, folders } = sharePointFolders
        if (connections.isError)
          return Promise.resolve('Reload the SharePoint connection before saving.')
        if (connections.isPending)
          return Promise.resolve('Wait for the SharePoint connections to load.')
        if (
          !connections.data.some((row) => row.id === documentDraft.fields.sharepoint_connection_id)
        )
          return Promise.resolve('Choose an available SharePoint connection.')
        if (scopes.isError) return Promise.resolve('Reload the SharePoint folders before saving.')
        if (scopes.isPending) return Promise.resolve('Wait for the SharePoint folders to load.')
        const folder = folders.find((item) => item.value === documentDraft.fields.source_scope_id)
        if (!folder) return Promise.resolve('Choose an available SharePoint folder.')
        if (folder.collectionId === documentDraft.collection_id)
          return Promise.resolve('Choose a separate empty collection for reader access.')
      }
      return client
        .createDocumentDraft(draftSettings(documentKind, documentDraft))
        .then((connection) => {
          setSavedDocument(connection.id)
          void queryClient.invalidateQueries({ queryKey: ['admin-data-sources'] })
          return null
        })
    }
    if (tableFlow && fromPackageBuilder)
      return register().then((error) => {
        if (!error) window.location.assign(PACKAGE_BUILDER_HREF)
        return error
      })
    if (tableFlow) return share()
    if (choice === 'csv') window.location.assign('/library?upload=1')
    if (choice === 'sharepoint' && sharePoint) onSharePoint()
    if (choice === 'claude_enterprise') onClaudeEnterprise()
    if (choice === 'google_drive' && googleDrive) onGoogleDrive()
    if (choice === 'confluence' && nativeConfluence) onConfluence()
    return null
  }

  const result = registered ? (
    <>
      <FactList
        label="Registration"
        facts={[
          { label: 'Registered', value: String(registered.ok.length) },
          { label: 'Already registered', value: String(registered.already.length) },
          {
            label: 'Failed',
            value: String(registered.failed.length),
            tone: registered.failed.length > 0 ? 'danger' : undefined,
          },
        ]}
      />
      {registered.failed.length > 0 && (
        <Note
          items={registered.failed.map((f) => ({
            id: f.name,
            tone: 'danger' as const,
            title: f.name,
            detail: f.error,
          }))}
        />
      )}
      {registered.unqueryable.length > 0 && (
        <Note
          heading="Registered, but not queryable yet"
          items={registered.unqueryable.map((f) => ({
            id: f.name,
            tone: 'warn' as const,
            title: f.name,
            detail: f.error,
          }))}
        />
      )}
      {choice === 'bigquery'
        ? registered.ok.length > registered.unqueryable.length && (
            <Note tone="neutral">
              Registered as live queries: nothing is copied, each query reads BigQuery directly.
            </Note>
          )
        : registered.ok.length > 0 && (
            <Note tone={registered.syncError ? 'warn' : 'neutral'}>
              {registered.syncError
                ? `The tables are registered, but starting the sync failed: ${registered.syncError}`
                : choice === 'snowflake'
                  ? 'Sync started — saved queries copy on this run; live queries read Snowflake directly.'
                  : choice === 'databricks'
                    ? 'Sync started — the warehouse runs the saved queries and copies the results.'
                    : 'Sync started — pulling the newly registered tables.'}
            </Note>
          )}
      {bundled && (
        <PackagesOutcome
          bundled={bundled}
          shares={shares}
          groups={groupsQuery.data ?? []}
          shareErrors={shareErrors}
        />
      )}
      {fromPackageBuilder ? (
        <p>
          The tables are registered. Add them to your package in the{' '}
          <AppLink href={PACKAGE_BUILDER_HREF}>package builder</AppLink>.
        </p>
      ) : bundled ? (
        <p>
          Change packages and who gets them any time in{' '}
          <AppLink href="/admin/data-packages">Data packages</AppLink>.
        </p>
      ) : (
        <p>
          People get these tables once they are in a data package that is shared with them. Bundle
          them in <AppLink href="/admin/data-packages">Data packages</AppLink>.
        </p>
      )}
    </>
  ) : null

  return (
    <PanelSteps
      open={open}
      onOpenChange={onOpenChange}
      title="Add source"
      subtitle={
        documentKind
          ? 'Save the connection settings before configuring reader access.'
          : documentKinds.length > 0
            ? 'Choose a table or document source.'
            : fromPackageBuilder
              ? 'Connect a project and choose its tables for your package.'
              : 'Connect a project, choose its tables, bundle them, share them — stop after any step.'
      }
      label="Add source steps"
      steps={steps}
      finishLabel={finishLabel}
      busyLabel={documentKind ? 'Saving draft…' : fromPackageBuilder ? 'Registering…' : 'Sharing…'}
      onFinish={onFinish}
      {...(documentKind
        ? {
            result: {
              label: 'Saved',
              body: (
                <>
                  <p>
                    Draft saved. Open the connection and add a credential for each team member who
                    needs access.
                  </p>
                  {savedDocument && (
                    <AppLink
                      href={`/admin/data-sources?source=${encodeURIComponent(savedDocument)}`}
                    >
                      Open connection settings
                    </AppLink>
                  )}
                </>
              ),
            },
          }
        : tableFlow
          ? { result: { label: 'Done', body: result } }
          : {})}
    />
  )
}
