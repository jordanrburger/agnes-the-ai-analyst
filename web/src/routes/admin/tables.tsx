import { useQuery, useQueryClient } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useMemo, useState } from 'react'
import { ApiError } from '../../api/errors'
import {
  BulkBar,
  ConfirmAction,
  DisplayMenu,
  IndexPage,
  Note,
  OverflowMenu,
  byUrgency,
  SectionTabs,
  type FacetSelection,
  type NoteItem,
} from '../../patterns'
import { sectionTabsFor } from '../../bootstrap'
import { toast } from '../../patterns/toast'
import { adminTablesApi } from '../../features/admin-tables/api'
import { AssignDialog } from '../../features/admin-tables/AssignDialog'
import { PolicyPanel } from '../../features/admin-tables/PolicyPanel'
import { policyApi } from '../../features/admin-tables/policyApi'
import { useCacheWarmup } from '../../features/admin-tables/CacheWarmup'
import { EditPanel } from '../../features/admin-tables/EditPanel'
import { editApi } from '../../features/admin-tables/editApi'
import { GroupByBucketDialog } from '../../features/admin-tables/GroupByBucketDialog'
import { packageApi } from '../../features/admin-tables/packageApi'
import { packageSlug } from '../../features/admin-tables/packageModel'
import {
  RegisterPanel,
  type RegisterForm,
  type RegisterSource,
} from '../../features/admin-tables/RegisterPanel'
import { registerClient } from '../../features/admin-tables/registerApi'
import { errorText, registerMessage, registerPicked } from '../../features/admin-tables/register'
import { editHref, TABLE_COLUMNS } from '../../features/admin-tables/columns'
import {
  DEFAULT_SORT,
  keboolaDisconnected,
  UNKNOWN_GROUP_FIX,
  unknownGroupPolicies,
  NO_PACKAGE,
  refreshNudgeRows,
  searchText,
  SORTS,
  sortRows,
  TABLE_FACETS,
  toTableRows,
} from '../../features/admin-tables/model'
import type { TableRow } from '../../features/admin-tables/types'
import { pluralWord, pluralize } from '../../patterns/pluralize'
import { searchFlag } from '../../searchParams'
import { useValidatedSearch } from '../../useValidatedSearch'
import { useBrand } from '../../brand'

const KEY = ['admin-tables'] as const
const FACET_KEYS = ['source', 'project', 'mode', 'package'] as const
const NUDGE_DISMISSED = 'agnes.adminTables.refreshModeNudgeDismissed'

interface TablesSearch {
  q?: string
  sort?: string
  source?: string[]
  project?: string[]
  mode?: string[]
  package?: string[]
  unpackaged?: boolean
  assign_to?: string
  edit?: string
  policy?: string
  group_by_bucket?: boolean
  new_package?: boolean
  edit_package?: string
}

const REGISTER_SOURCES: { source: RegisterSource; label: string }[] = [
  { source: 'keboola', label: 'Keboola' },
  { source: 'bigquery', label: 'BigQuery' },
  { source: 'databricks', label: 'Databricks' },
  { source: 'snowflake', label: 'Snowflake' },
]

const JIRA_DOCS = {
  label: 'Jira',
  hint: 'Webhook-driven: see the admin guide',
  href: '/documentation/admin-guide',
}

function list(value: unknown): string[] | undefined {
  const values = (Array.isArray(value) ? value : [value]).filter(
    (v): v is string => typeof v === 'string' && v !== '',
  )
  return values.length > 0 ? values : undefined
}

function validateSearch(raw: Record<string, unknown>): TablesSearch {
  const text = (value: unknown) => (typeof value === 'string' && value !== '' ? value : undefined)
  const sort = SORTS.find((s) => s.value === raw.sort && s.value !== DEFAULT_SORT)?.value
  const result: TablesSearch = {
    ...(text(raw.q) && { q: text(raw.q) }),
    ...(sort && { sort }),
    ...(searchFlag(raw.unpackaged) && { unpackaged: true }),
    ...(searchFlag(raw.group_by_bucket) && { group_by_bucket: true }),
    ...(searchFlag(raw.new_package) && { new_package: true }),
    ...(text(raw.edit_package) && { edit_package: text(raw.edit_package) }),
    ...(text(raw.assign_to) && { assign_to: text(raw.assign_to) }),
    ...(text(raw.edit) && { edit: text(raw.edit) }),
    ...(text(raw.policy) && { policy: text(raw.policy) }),
  }
  for (const key of FACET_KEYS) {
    const values = list(raw[key])
    if (values) result[key] = values
  }
  return result
}

export const Route = createFileRoute('/admin/tables')({
  validateSearch,
  component: AdminTablesRoute,
})

function widenTables(error: unknown): number | null {
  if (!(error instanceof ApiError) || error.status !== 409) return null
  const detail = error.detail as { reason?: unknown; tables?: unknown } | undefined
  if (detail?.reason !== 'enforcement_mode_would_widen') return null
  return Array.isArray(detail.tables) ? detail.tables.length : 1
}

function readDismissed(): boolean {
  try {
    return window.sessionStorage.getItem(NUDGE_DISMISSED) === '1'
  } catch {
    return false
  }
}

function AdminTablesRoute() {
  const brand = useBrand()
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => adminTablesApi(api), [api])
  const policies = useMemo(() => policyApi(api), [api])
  const edits = useMemo(() => editApi(api), [api])
  const registers = useMemo(() => registerClient(api), [api])
  const packageClient = useMemo(() => packageApi(api), [api])
  const queryClient = useQueryClient()
  const navigate = Route.useNavigate()
  const search = useValidatedSearch(Route)
  const sort = search.sort ?? DEFAULT_SORT

  const [selected, setSelected] = useState<ReadonlySet<string>>(new Set())
  const [assigning, setAssigning] = useState<TableRow[]>([])
  const [createdPackage, setCreatedPackage] = useState<string | null>(null)
  const [unregistering, setUnregistering] = useState<TableRow[]>([])
  const [widening, setWidening] = useState<{ rows: TableRow[]; count: number } | null>(null)
  const [nudgeDismissed, setNudgeDismissed] = useState(readDismissed)
  const [busy, setBusy] = useState(false)
  const [registering, setRegistering] = useState<RegisterSource | null>(null)
  const [registerBusy, setRegisterBusy] = useState(false)

  useEffect(() => {
    document.title = `Tables — ${bootstrap.instance.name}`
  }, [bootstrap.instance.name])

  const setSearch = (patch: Partial<TablesSearch>) =>
    void navigate({
      search: (prev) => validateSearch({ ...prev, ...patch }),
      replace: true,
      resetScroll: false,
    })

  const registry = useQuery({ queryKey: [...KEY, 'registry'], queryFn: client.registry })
  const overview = useQuery({ queryKey: [...KEY, 'overview'], queryFn: client.overview })
  const policyRow = search.policy ? registry.data?.find((r) => r.id === search.policy) : undefined
  const editRow = search.edit ? registry.data?.find((r) => r.id === search.edit) : undefined

  useEffect(() => {
    if (search.new_package) window.location.replace('/admin/data-packages/new')
    else if (search.edit_package)
      window.location.replace(
        `/admin/data-packages/${encodeURIComponent(search.edit_package)}/edit`,
      )
  }, [search.new_package, search.edit_package])
  const packages = useQuery({ queryKey: [...KEY, 'packages'], queryFn: client.packages })

  const all = useMemo(
    () => (registry.data ? toTableRows(registry.data, overview.data) : undefined),
    [registry.data, overview.data],
  )
  const rows = useMemo(() => (all ? sortRows(all, sort) : undefined), [all, sort])

  const packageById = useMemo(() => {
    const byId = new Map<string, string>()
    for (const t of all ?? [])
      for (const p of t.delivery?.packages ?? []) byId.set(p.id, p.name || p.id)
    for (const p of packages.data ?? []) byId.set(p.id, p.name)
    return byId
  }, [all, packages.data])
  const packageIdByName = useMemo(
    () => new Map([...packageById].map(([id, name]) => [name, id])),
    [packageById],
  )
  const assignTarget = search.assign_to
    ? { id: search.assign_to, name: packageById.get(search.assign_to) ?? search.assign_to }
    : null

  const selection: FacetSelection = useMemo(() => {
    const packageValues = [
      ...(search.package ?? []).map((value) => packageById.get(value) ?? value),
      ...(search.unpackaged ? [NO_PACKAGE] : []),
    ]
    return {
      ...(search.source && { source: search.source }),
      ...(search.project && { project: search.project }),
      ...(search.mode && { mode: search.mode }),
      ...(packageValues.length > 0 && { package: packageValues }),
    }
  }, [search.source, search.project, search.mode, search.package, search.unpackaged, packageById])

  const onFacetsChange = (next: FacetSelection) =>
    setSearch({
      source: list(next.source),
      project: list(next.project),
      mode: list(next.mode),
      package: list(
        (next.package ?? [])
          .filter((name) => name !== NO_PACKAGE)
          .map((name) => packageIdByName.get(name) ?? name),
      ),
      unpackaged: next.package?.includes(NO_PACKAGE) ? true : undefined,
    })

  const chosen = (rows ?? []).filter((t) => selected.has(t.id))
  const refresh = () => queryClient.invalidateQueries({ queryKey: KEY })

  const settle = async (
    targets: TableRow[],
    action: (t: TableRow) => Promise<unknown>,
  ): Promise<{ failed: TableRow[]; errors: unknown[] }> => {
    setBusy(true)
    const results = await Promise.allSettled(targets.map(action))
    setBusy(false)
    void refresh()
    const failed: TableRow[] = []
    const errors: unknown[] = []
    results.forEach((result, i) => {
      const target = targets[i]
      if (result.status === 'rejected' && target) {
        failed.push(target)
        errors.push(result.reason)
      }
    })
    return { failed, errors }
  }

  const reportFailures = (targets: TableRow[], failed: number, verb: string, first: unknown) => {
    const n = targets.length
    toast(
      n === 1
        ? `Could not ${verb} “${targets[0]?.name ?? ''}”: ${errorText(first)}`
        : failed === n
          ? `None of the ${n} tables could be ${verb === 'sync' ? 'synced' : verb + 'ed'}: ${errorText(first)}`
          : `${failed} of ${n} tables failed: ${errorText(first)} The rest succeeded.`,
      'error',
    )
  }

  const registerTables = async (form: RegisterForm) => {
    if (form.tables.length === 0) return
    setRegisterBusy(true)
    const outcome = await registerPicked(registers, form)
    setRegisterBusy(false)
    void refresh()
    const { text, tone } = registerMessage(outcome)
    toast(text, tone)
    for (const warning of outcome.warnings) toast(warning, 'warning')
    if (outcome.failed.length === 0) setRegistering(null)
  }

  const syncNow = async (targets: TableRow[]) => {
    if (targets.length === 0) return
    setBusy(true)
    try {
      await client.sync(targets.map((t) => t.id))
      toast(
        targets.length === 1
          ? `Sync started for “${targets[0]?.id ?? ''}”`
          : `Sync started for ${targets.length} tables`,
        'success',
      )
      setSelected(new Set())
    } catch (error) {
      toast(
        error instanceof ApiError && error.status === 409
          ? 'Sync already running — wait for it to finish, then try again.'
          : `Could not start the sync: ${errorText(error)}`,
        'error',
      )
    } finally {
      setBusy(false)
      void refresh()
    }
  }

  const assign = async (packageId: string) => {
    const targets = assigning
    const name = packageById.get(packageId) ?? packageId
    const { failed, errors } = await settle(targets, (t) => client.addToPackage(packageId, t.id))
    if (failed.length > 0) {
      reportFailures(targets, failed.length, 'add', errors[0])
      setAssigning(failed)
      return
    }
    setAssigning([])
    setCreatedPackage(null)
    setSelected(new Set())
    toast(
      targets.length === 1
        ? `Added “${targets[0]?.name ?? ''}” to ${name}`
        : `Added ${targets.length} tables to ${name}`,
      'success',
    )
  }

  const createAndAssign = async (name: string) => {
    const targets = assigning
    setBusy(true)
    let created: { id: string }
    try {
      created = await packageClient.create(name, packageSlug(name))
    } catch (error) {
      setBusy(false)
      toast(`Could not create the package “${name}”: ${errorText(error)}`, 'error')
      return
    }
    setBusy(false)
    await queryClient.invalidateQueries({ queryKey: [...KEY, 'packages'] })
    const { failed, errors } = await settle(targets, (t) =>
      packageClient.addTable(created.id, t.id),
    )
    if (failed.length > 0) {
      reportFailures(targets, failed.length, 'add', errors[0])
      setCreatedPackage(created.id)
      setAssigning(failed)
      return
    }
    setCreatedPackage(null)
    setAssigning([])
    setSelected(new Set())
    toast(
      targets.length === 1
        ? `Created ${name} and added “${targets[0]?.name ?? ''}”`
        : `Created ${name} and added ${targets.length} tables`,
      'success',
    )
  }

  const unregister = async (targets: TableRow[], confirmWiden: boolean) => {
    const { failed, errors } = await settle(targets, (t) => client.unregister(t.id, confirmWiden))
    setUnregistering([])
    setWidening(null)
    const done = targets.length - failed.length
    if (done > 0) {
      setSelected(new Set())
      toast(
        done === 1 ? 'Table unregistered successfully' : `${done} tables unregistered`,
        'success',
      )
    }
    if (failed.length === 0) return
    const widen = failed.filter((_, i) => widenTables(errors[i]) !== null)
    if (!confirmWiden && widen.length > 0) {
      const count = errors.reduce<number>((sum, e) => sum + (widenTables(e) ?? 0), 0)
      setWidening({ rows: widen, count })
    }
    const other = errors.filter((e) => widenTables(e) === null)
    if (other.length > 0) reportFailures(targets, other.length, 'unregister', other[0])
  }

  const nudge = useMemo(() => (all ? refreshNudgeRows(all) : []), [all])
  const switchToOnChange = async (targets: TableRow[] = nudge) => {
    const { failed, errors } = await settle(targets, (t) => client.refreshOnChange(t.id))
    if (failed.length > 0) {
      reportFailures(targets, failed.length, 'switch', errors[0])
      return
    }
    toast(
      `${pluralize(targets.length, 'table', 'tables')} now refresh when the data changes`,
      'success',
    )
  }
  const dismissNudge = () => {
    try {
      window.sessionStorage.setItem(NUDGE_DISMISSED, '1')
    } catch {
      return setNudgeDismissed(true)
    }
    setNudgeDismissed(true)
  }

  const cache = useCacheWarmup(api)
  const disconnected = all ? keboolaDisconnected(all, overview.data) : 0
  const drafts = overview.data?.semantic_draft_pending_count ?? 0

  const notices: NoteItem[] = []
  if (assignTarget)
    notices.push({
      id: 'assigning',
      tone: 'neutral',
      title: `Adding tables to ${assignTarget.name}`,
      detail: 'Tick the tables below, then press the bar’s button.',
      action: { label: 'Done', onClick: () => setSearch({ assign_to: undefined }) },
    })
  if (disconnected > 0)
    notices.push({
      id: 'keboola-disconnected',
      tone: 'warn',
      title: 'Keboola is not connected',
      detail: `${pluralize(disconnected, 'registered table points', 'registered tables point')} at it and cannot sync until a project is connected.`,
      action: { label: 'Connect a project', href: '/admin/data-sources?add=1' },
    })
  const unknownGroups = all ? unknownGroupPolicies(all) : []
  if (unknownGroups.length > 0)
    notices.push({
      id: 'policy-unknown-groups',
      tone: 'warn',
      title: `${pluralize(unknownGroups.length, 'table has a policy that names', 'tables have policies that name')} a group that does not exist`,
      detail: `${unknownGroups
        .slice(0, 3)
        .map((u) => `${u.table}: ${u.groups.join(', ')}`)
        .join(
          '; ',
        )}${unknownGroups.length > 3 ? `; and ${unknownGroups.length - 3} more` : ''}. ${UNKNOWN_GROUP_FIX}`,
      action: {
        label: 'Edit policy',
        onClick: () => setSearch({ policy: unknownGroups[0]!.id }),
      },
    })
  if (cache.item) notices.push(cache.item)
  if (drafts > 0)
    notices.push({
      id: 'semantic-drafts',
      tone: 'neutral',
      title: `${drafts}${overview.data?.semantic_draft_pending_overflow ? '+' : ''} ${pluralWord(drafts, 'table awaits', 'tables await')} approval of a suggested model`,
      detail: overview.data?.studio_enabled
        ? `${brand.full} drafted one for each table with no semantic-layer coverage. Nothing it drafts is applied until you approve it.`
        : `${brand.full} drafted one for each table with no semantic-layer coverage. Reviewing them needs the Studio surface — set studio.enabled.`,
      action: overview.data?.studio_enabled
        ? { label: 'Review the queue', href: '/admin/studio/suggestions' }
        : undefined,
    })
  if (nudge.length > 0 && !nudgeDismissed)
    notices.push({
      id: 'refresh-nudge',
      tone: 'neutral',
      title: pluralize(
        nudge.length,
        'Keboola table downloads on every sync, even when nothing changed',
        'Keboola tables download on every sync, even when nothing changed',
      ),
      action: {
        label: 'Refresh when the data changes',
        onClick: () => {
          if (!busy) void switchToOnChange()
        },
      },
      onDismiss: dismissNudge,
      dismissLabel: 'Not now',
    })
  notices.push({
    id: 'sharing-per-package',
    tone: 'neutral',
    title: 'Sharing is managed per data package',
    detail:
      'A table reaches people through the packages that carry it, so grants are set on the package, never on a row here.',
  })
  const ordered = byUrgency(notices)
  const notice = <Note items={ordered} />

  const rowMenu = (t: TableRow) => [
    { label: 'Edit table…', href: editHref(t.id) },
    { label: 'Sync now', onSelect: () => void syncNow([t]) },
    { label: 'Add to a data package…', onSelect: () => setAssigning([t]) },
    ...(t.internal
      ? []
      : [{ label: 'Access policy…', onSelect: () => setSearch({ policy: t.id }) }]),
    ...(refreshNudgeRows([t]).length > 0
      ? [{ label: 'Refresh on change', onSelect: () => void switchToOnChange([t]) }]
      : []),
    { label: 'Who reaches this?', href: `/admin/groups#table:${encodeURIComponent(t.id)}` },
    { label: 'Sync history', href: '/admin/sync' },
    { label: 'Unregister table…', danger: true, onSelect: () => setUnregistering([t]) },
  ]

  const filtered = Boolean(search.q) || Object.values(selection).some((values) => values.length > 0)
  const unregisterOne = unregistering.length === 1 ? unregistering[0] : undefined

  return (
    <IndexPage<TableRow>
      header={{
        eyebrow: 'Data',
        title: 'Tables',
        subtitle: `Every table ${brand.full} reads from a connected source: how it syncs, which data packages carry it and who it reaches. People reach a table only through the packages that carry it.`,
        menu: [cache.menuItem],
      }}
      tabs={<SectionTabs items={sectionTabsFor(bootstrap, '/admin/tables')} />}
      notice={notice}
      primaryAction={{
        label: 'Register table',
        menu: [
          ...REGISTER_SOURCES.map(({ source, label }) => ({
            label,
            onClick: () => setRegistering(source),
          })),
          JIRA_DOCS,
        ],
      }}
      query={{
        data: rows,
        isPending: registry.isPending,
        isError: registry.isError,
        error: registry.error,
      }}
      search={{
        label: 'Search tables',
        placeholder: 'Search by name, source, bucket or package',
        value: search.q ?? '',
        onChange: (q) => setSearch({ q }),
        searchText,
      }}
      facets={{
        label: 'Filter tables',
        list: TABLE_FACETS,
        selection,
        onChange: onFacetsChange,
        noun: 'table',
      }}
      display={
        <DisplayMenu
          ordering={{ items: SORTS, value: sort, onChange: (value) => setSearch({ sort: value }) }}
          changed={sort !== DEFAULT_SORT}
          onReset={() => setSearch({ sort: undefined })}
        />
      }
      body={{
        columns: TABLE_COLUMNS,
        rowKey: (t: TableRow) => t.id,
        rowActions: (t: TableRow) =>
          t.internal ? null : <OverflowMenu label={`Actions for ${t.name}`} items={rowMenu(t)} />,
        selection: {
          selected,
          onChange: setSelected,
          label: (t: TableRow) => `Select ${t.name}`,
          selectable: (t: TableRow) => !t.internal,
        },
        emptyAction: null,
        messages: {
          loading: 'Loading tables…',
          empty: filtered
            ? {
                title: 'No table matches',
                message: 'Try a different search, or clear the filters above.',
              }
            : {
                title: 'No tables registered yet',
                message:
                  'Register one from a connected source, then bundle it into a package so analysts can pull it.',
              },
          nothingFound: 'No table matches this search. Try a shorter search term.',
          failed: registry.error
            ? 'Failed to load tables: ' + errorText(registry.error)
            : undefined,
        },
      }}
    >
      {chosen.length > 0 ? (
        <BulkBar
          count={chosen.length}
          label="Actions for selected tables"
          busy={busy}
          onClear={() => setSelected(new Set())}
          actions={[
            assignTarget
              ? {
                  label: `Add to ${assignTarget.name}…`,
                  onClick: () => {
                    setAssigning(chosen)
                  },
                }
              : { label: 'Add to a data package…', onClick: () => setAssigning(chosen) },
            { label: 'Sync now', onClick: () => void syncNow(chosen) },
            { label: 'Unregister…', tone: 'danger', onClick: () => setUnregistering(chosen) },
          ]}
        />
      ) : null}
      {cache.dialog}
      {assigning.length > 0 ? (
        <AssignDialog
          key={createdPackage ?? 'assign'}
          count={assigning.length}
          packages={packages.data ?? []}
          loading={packages.isPending}
          error={packages.error}
          initialPackage={createdPackage ?? assignTarget?.id ?? ''}
          busy={busy}
          onSubmit={(packageId) => void assign(packageId)}
          onCreate={(name) => void createAndAssign(name)}
          onCancel={() => {
            setAssigning([])
            setCreatedPackage(null)
          }}
        />
      ) : null}
      <ConfirmAction
        open={unregistering.length > 0}
        title={
          unregisterOne
            ? `Unregister “${unregisterOne.name}”?`
            : `Unregister ${unregistering.length} tables?`
        }
        body={
          unregisterOne
            ? (unregisterOne.delivery?.packages.length ?? 0) > 0
              ? 'It is in a data package. Unregistering removes it from sync and from every data package that includes it, and revokes any direct access grants on it. This cannot be undone.'
              : 'This removes it from sync, revokes any direct access grants on it, and cleans up user subscriptions. This cannot be undone.'
            : 'This removes them from sync, takes any that are in a data package out of it, and revokes any direct access grants on them. This cannot be undone.'
        }
        confirmLabel={unregisterOne ? 'Unregister' : `Unregister ${unregistering.length}`}
        busyLabel="Unregistering…"
        busy={busy}
        tone="danger"
        onCancel={() => setUnregistering([])}
        onConfirm={() => void unregister(unregistering, false)}
      />
      <ConfirmAction
        open={widening !== null}
        title="Widen BigQuery access?"
        body={`${pluralize(widening?.count ?? 0, 'BigQuery table', 'BigQuery tables')} would stop reading as each person and read with the connection’s service identity instead. People may then see rows and columns BigQuery denies them.`}
        confirmLabel="Yes, widen access"
        busyLabel="Unregistering…"
        busy={busy}
        tone="danger"
        onCancel={() => setWidening(null)}
        onConfirm={() => widening && void unregister(widening.rows, true)}
      />
      {policyRow ? (
        <PolicyPanel
          key={policyRow.id}
          row={policyRow}
          client={policies}
          policiesEnabled={overview.data?.access_policies_enabled !== false}
          onClose={() => setSearch({ policy: undefined })}
        />
      ) : null}
      {editRow ? (
        <EditPanel
          key={editRow.id}
          row={editRow}
          client={edits}
          onClose={() => setSearch({ edit: undefined })}
          onAddToPackage={() => {
            const target = all?.find((t) => t.id === editRow.id)
            if (target) setAssigning([target])
          }}
        />
      ) : null}
      <GroupByBucketDialog
        open={Boolean(search.group_by_bucket) && Boolean(registry.data)}
        onClose={() => setSearch({ group_by_bucket: undefined })}
        rows={registry.data ?? []}
        api={api}
        onDone={() => void refresh()}
      />
      <RegisterPanel
        open={registering !== null}
        onOpenChange={(open) => {
          if (!open) setRegistering(null)
        }}
        source={registering ?? 'keboola'}
        client={registers}
        busy={registerBusy}
        onSubmit={(form) => void registerTables(form)}
      />
    </IndexPage>
  )
}
