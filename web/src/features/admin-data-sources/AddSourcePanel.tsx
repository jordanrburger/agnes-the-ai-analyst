import { Checkbox, FormGroup, Label, Select, TextInput } from '@keboola/design'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useState, type ReactNode } from 'react'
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
  ConnectError,
  EMPTY_KEBOOLA_FORM,
  checkKeboolaForm,
  connectKeboola,
  type Connected,
  type KeboolaForm,
} from './connect'
import {
  QUERY_MODES,
  bucketNodes,
  isBucketKey,
  newPick,
  passesRegisterCheck,
  registerBody,
  searchTables,
  selectedKeys,
  tableNodes,
  toggleBucket,
  type QueryMode,
  type TablePick,
} from './tablePicks'
import type { DataSource } from './types'

type Family = 'keboola' | 'csv' | 'jira'
type Choice = Family | `project:${string}`

const FAMILIES: readonly Family[] = ['keboola', 'csv', 'jira']

export function initialChoice(add: string | undefined): Choice {
  return FAMILIES.find((f) => f === add) ?? (add === 'local' ? 'csv' : 'keboola')
}

interface Registered {
  ok: string[]
  already: string[]
  failed: { name: string; error: string }[]
  syncError: string | null
}

export interface AddSourcePanelProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  client: AdminDataSourcesClient
  sources: readonly DataSource[]
  initial: Choice
  brand: string
  uploadsShared: boolean
}

const projectChoice = (id: string): Choice => `project:${id}`
const projectId = (choice: Choice) =>
  choice.startsWith('project:') ? choice.slice('project:'.length) : null

const detailOf = (error: unknown) => (error instanceof Error ? error.message : String(error))

function tablesCount(source: DataSource | undefined): string {
  const n = source?.tables?.count ?? 0
  if (n === 0) return 'No tables yet'
  return `${n} ${n === 1 ? 'table' : 'tables'}`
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
          : 'It starts private to you. When the upload finishes you land on its page in the Library: share it there, or add the table to a data package to reach everyone the package is shared with.'}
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
  initial,
  brand,
  uploadsShared,
}: AddSourcePanelProps) {
  const queryClient = useQueryClient()
  const [choice, setChoice] = useState<Choice>(initial)
  const [form, setForm] = useState<KeboolaForm>(EMPTY_KEBOOLA_FORM)
  const [savedId, setSavedId] = useState<string | null>(null)
  const [failure, setFailure] = useState<ConnectError | null>(null)
  const [connected, setConnected] = useState<Connected | null>(null)
  const [renameError, setRenameError] = useState<string | null>(null)
  const [discardError, setDiscardError] = useState<string | null>(null)
  const [picks, setPicks] = useState<Map<string, TablePick>>(new Map())
  const [registered, setRegistered] = useState<Registered | null>(null)

  const [wasOpen, setWasOpen] = useState(open)
  if (open !== wasOpen) {
    setWasOpen(open)
    if (open) {
      setChoice(initial)
      setForm(EMPTY_KEBOOLA_FORM)
      setSavedId(null)
      setFailure(null)
      setConnected(null)
      setRenameError(null)
      setDiscardError(null)
      setPicks(new Map())
      setRegistered(null)
    }
  }

  const projects = useQuery({
    queryKey: ['admin-data-sources', 'keboola-connections'],
    queryFn: () => client.connections('keboola'),
    enabled: open,
  })
  const rows = projects.data ?? []
  const browsable = rows.filter((c) => c.has_secret || Boolean(c.token_env?.trim()))
  const tokenless = rows.length - browsable.length
  const chosenProject = projectId(choice)
  const connectionId = chosenProject ?? connected?.id ?? null

  const listingKey = ['admin-data-sources', 'tables', connectionId] as const
  const listing = () =>
    queryClient.fetchQuery({
      queryKey: listingKey,
      queryFn: () => client.tables(connectionId ?? ''),
      staleTime: 60_000,
    })
  const cachedListing = connectionId
    ? queryClient.getQueryData<Awaited<ReturnType<typeof client.tables>>>(listingKey)
    : undefined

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
    const [bucket, ...rest] = pick.node.id.split('/')
    setPicks((current) => {
      const next = new Map(current)
      if (on) next.set(pick.node.id, newPick(bucket ?? '', rest.join('/')))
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
        {!passesRegisterCheck(entry.table) && (
          <TextInput
            aria-label={`Table name for ${entry.table}`}
            value={entry.name}
            onValueChange={(name) => updatePick(entry.key, { name })}
            autoComplete="off"
            spellCheck={false}
          />
        )}
        <Select
          aria-label={`How ${entry.table} is queried`}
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
      setSavedId(result.id)
      setConnected(result)
      setPicks(new Map())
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

  const register = async (): Promise<string | null> => {
    if (!connectionId) return 'Connect a project first.'
    const ready = [...picks.values()]
    const unnamed = ready.find((p) => !passesRegisterCheck(p.name))
    if (unnamed)
      return `“${unnamed.name || unnamed.table}” is not a valid table name — use lowercase letters, digits and underscores, starting with a letter.`
    const outcome: Registered = { ok: [], already: [], failed: [], syncError: null }
    for (const pick of ready) {
      try {
        const row = await client.register(registerBody(pick, connectionId))
        outcome.ok.push(row.id)
      } catch (error) {
        if (error instanceof ApiError && error.status === 409) outcome.already.push(pick.name)
        else outcome.failed.push({ name: pick.name, error: detailOf(error) })
      }
    }
    void queryClient.invalidateQueries({ queryKey: ['admin-data-sources'] })
    if (outcome.ok.length === 0 && outcome.already.length === 0)
      return `No table was registered. ${outcome.failed.map((f) => `${f.name}: ${f.error}`).join(' · ')}`
    if (outcome.ok.length > 0)
      outcome.syncError = await client.sync(outcome.ok).then(
        () => null,
        (error: unknown) => detailOf(error),
      )
    setRegistered(outcome)
    return null
  }

  const projectName = connected?.name ?? rows.find((c) => c.id === chosenProject)?.name ?? ''

  const sourceItems = [
    {
      value: 'keboola' as Choice,
      title: browsable.length > 0 ? 'Connect a new Keboola project' : 'Keboola project',
      description: 'Buckets & tables, synced copies or live',
      leading: <LogoOrMonogram name="Keboola" seed="keboola" size={24} />,
    },
    ...browsable.map((c) => ({
      value: projectChoice(c.id),
      title: `Add tables from ${c.name}`,
      description: `Keboola · ${tablesCount(sources.find((s) => s.id === c.id))}`,
      leading: <LogoOrMonogram name={c.name} seed="keboola" size={24} />,
      searchText: c.name,
    })),
    {
      value: 'csv' as Choice,
      title: 'CSV / files',
      description: 'Upload a file, nothing to connect',
      leading: <LogoOrMonogram name="Files" seed="local" size={24} />,
      detail: <GuideCsv brand={brand} uploadsShared={uploadsShared} />,
    },
    {
      value: 'jira' as Choice,
      title: 'Jira',
      description: 'Real-time via webhooks',
      leading: <LogoOrMonogram name="Jira" seed="jira" size={24} />,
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
          value={choice}
          onChange={(next) => {
            setChoice(next)
            setPicks(new Map())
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
              : `${tokenless} other Keboola ${tokenless === 1 ? 'project still needs' : 'projects still need'} a token.`}
          </Note>
        )}
      </>
    ),
    ...(choice === 'csv' ? { submitLabel: 'Upload a file' } : {}),
  }

  const connectStep: PanelStep = {
    label: 'Connect',
    body: (
      <>
        <KeboolaFields value={form} onChange={setForm} brand={brand} />
        {failure?.connectionId && (
          <Note tone="neutral" action={{ label: 'Discard it', onClick: () => void discard() }}>
            The connection was saved — fix the URL or token above and retry; it is reused, not
            duplicated.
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
    body: (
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
    validate: () => (picks.size > 0 ? null : 'Select at least one table.'),
  }

  const tableFlow = choice === 'keboola' || chosenProject !== null
  const steps: PanelStep[] =
    choice === 'keboola'
      ? [sourceStep, connectStep, tablesStep]
      : chosenProject
        ? [
            {
              ...sourceStep,
              validate: () => (projectName ? null : 'Pick a project to add tables from.'),
            },
            tablesStep,
          ]
        : [sourceStep]

  const count = picks.size
  const finishLabel = tableFlow
    ? count === 0
      ? 'Register & sync'
      : `Register ${count === 1 ? '1 table' : `${count} tables`} & sync`
    : choice === 'csv'
      ? 'Upload a file'
      : 'Close'

  const onFinish = (): Promise<string | null> | null => {
    if (tableFlow) return register()
    if (choice === 'csv') window.location.assign('/library?upload=1')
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
      {registered.ok.length > 0 && (
        <Note tone={registered.syncError ? 'warn' : 'neutral'}>
          {registered.syncError
            ? `The tables are registered, but starting the sync failed: ${registered.syncError}`
            : 'Sync started — pulling the newly registered tables.'}
        </Note>
      )}
      <p>
        People get these tables once they are in a data package that is shared with them. Bundle
        them in <AppLink href="/admin/data-packages">Data packages</AppLink>.
      </p>
    </>
  ) : null

  return (
    <PanelSteps
      open={open}
      onOpenChange={onOpenChange}
      title="Add source"
      subtitle="Connect a project and choose its tables — stop after any step."
      label="Add source steps"
      steps={steps}
      finishLabel={finishLabel}
      busyLabel="Registering…"
      onFinish={onFinish}
      {...(tableFlow ? { result: { label: 'Done', body: result } } : {})}
    />
  )
}
