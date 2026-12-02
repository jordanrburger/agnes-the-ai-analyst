import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useMemo, useState } from 'react'
import { sectionTabsFor } from '../../bootstrap'
import {
  CodeBlock,
  ConfirmAction,
  FactList,
  formatAbsolute,
  IndexPage,
  IndexSection,
  Note,
  RowActions,
  SectionTabs,
  SidePanel,
  ViewTabs,
  type FacetSelection,
  type NoteItem,
} from '../../patterns'
import { toast } from '../../patterns/toast'
import {
  isSwitchedOff,
  needsPostgres,
  semanticLayerApi,
} from '../../features/admin-semantic-layer/api'
import {
  coverageColumns,
  coverageSearchText,
} from '../../features/admin-semantic-layer/coverageColumns'
import {
  FEEDBACK_COLUMNS,
  feedbackSearchText,
  FINDING_COLUMNS,
  findingSearchText,
  MUTE_COLUMNS,
  muteSearchText,
  UNREADABLE_COLUMNS,
  unreadableSearchText,
} from '../../features/admin-semantic-layer/columns'
import { MuteDialog, ResolveDialog, TagDialog } from '../../features/admin-semantic-layer/dialogs'
import { healthFindings } from '../../features/admin-semantic-layer/health'
import type {
  CoverageCell,
  CoverageSource,
  FeedbackItem,
  Lens,
  SyncSummary,
  UnreadableTable,
} from '../../features/admin-semantic-layer/types'
import { humanError } from '../../api/errorMessages'
import { termParams, useUrlSearchTerm } from '../../patterns/listState'
import { useValidatedSearch } from '../../useValidatedSearch'

const KEY = ['admin-semantic-layer'] as const
const LENSES: readonly Lens[] = ['coverage', 'health', 'mute', 'feedback']

interface SemanticLayerSearch {
  tab?: Lens
  q?: string
  status?: string
  tag_source?: string
  tag_type?: string
  unreadable_q?: string
}

function validateSearch(raw: Record<string, unknown>): SemanticLayerSearch {
  const text = (value: unknown) => (typeof value === 'string' && value !== '' ? value : undefined)
  const tab = LENSES.find((lens) => lens === raw.tab)
  const q = text(raw.q)
  const status = text(raw.status)
  const tagSource = text(raw.tag_source)
  const tagType = text(raw.tag_type)
  return {
    ...(tab && tab !== 'coverage' && { tab }),
    ...(q && { q }),
    ...(status && { status }),
    ...(tagSource && { tag_source: tagSource }),
    ...(tagType && { tag_type: tagType }),
    ...termParams(raw, ['unreadable_q']),
  }
}

export const Route = createFileRoute('/admin/semantic-layer')({
  validateSearch,
  component: AdminSemanticLayerRoute,
})

function syncText(sync: SyncSummary | undefined): string {
  if (!sync) return ''
  const at = (value: string | null | undefined) => (value ? formatAbsolute(value) : 'unknown time')
  if (sync.last_status === 'ok') return `Last run ${at(sync.last_completed_at)} — OK.`
  if (sync.last_status === 'error')
    return `Last run (${at(sync.last_completed_at)}) failed: ${String(sync.last_result ?? 'unknown error')}`
  if (sync.fallback_last_sync_at)
    return `Last source sync ${at(sync.fallback_last_sync_at)} across ${sync.fallback_synced_count} of ${sync.fallback_source_count} source(s) — no sweep since this instance restarted.`
  if (sync.fallback_unavailable) return 'Sync status unavailable.'
  return 'Never synced yet.'
}

function postgresNote(what: string) {
  return (
    <Note tone="warn" action={{ label: 'Database backend', href: '/admin/database' }}>
      {what} needs the Postgres app-state backend — this instance still runs the DuckDB one. Migrate
      it to see this report.
    </Note>
  )
}

function failedText(what: string, error: unknown): string | undefined {
  return error instanceof Error ? `Failed to load ${what}: ${error.message}` : undefined
}

interface OpenCell {
  source: CoverageSource
  domain: string
  cell: CoverageCell
}

function AdminSemanticLayerRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => semanticLayerApi(api), [api])
  const queryClient = useQueryClient()
  const navigate = Route.useNavigate()
  const routed = useValidatedSearch(Route)
  const search = useMemo(() => validateSearch(routed), [routed])
  const lens: Lens = search.tab ?? 'coverage'
  const filterText = search.q ?? ''
  const feedbackStatus = search.status === 'all' ? '' : (search.status ?? 'open')

  const [openCell, setOpenCell] = useState<OpenCell | null>(null)
  const [tagging, setTagging] = useState(Boolean(search.tag_source || search.tag_type))
  const [muting, setMuting] = useState(false)
  const [resolving, setResolving] = useState<FeedbackItem | null>(null)
  const [granting, setGranting] = useState<UnreadableTable | null>(null)
  const { term: unreadableFilter, setTerm: setUnreadableFilter } = useUrlSearchTerm('unreadable_q')

  useEffect(() => {
    document.title = `Semantic layer health — ${bootstrap.instance.name}`
  }, [bootstrap.instance.name])

  const setSearch = (patch: Partial<SemanticLayerSearch>) =>
    void navigate({
      search: (prev) => validateSearch({ ...prev, ...patch }),
      replace: true,
      resetScroll: false,
    })

  const context = useQuery({ queryKey: [...KEY, 'context'], queryFn: client.context })
  const coverage = useQuery({
    queryKey: [...KEY, 'coverage'],
    queryFn: client.coverage,
    enabled: lens === 'coverage',
    retry: (count, error) => !needsPostgres(error) && count < 2,
  })
  const health = useQuery({
    queryKey: [...KEY, 'health'],
    queryFn: client.health,
    enabled: lens === 'health',
    retry: (count, error) => !needsPostgres(error) && count < 2,
  })
  const unreadable = useQuery({
    queryKey: [...KEY, 'drafter-unreadable'],
    queryFn: client.drafterUnreadable,
    enabled: lens === 'health',
    retry: (count, error) => !isSwitchedOff(error) && count < 2,
  })
  const mutes = useQuery({
    queryKey: [...KEY, 'mutes'],
    queryFn: client.mutes,
    enabled: lens === 'mute',
    retry: (count, error) => !needsPostgres(error) && count < 2,
  })
  const feedback = useQuery({
    queryKey: [...KEY, 'feedback'],
    queryFn: () => client.feedback(''),
    enabled: lens === 'feedback',
    retry: (count, error) => !needsPostgres(error) && count < 2,
  })

  const invalidate = () => queryClient.invalidateQueries({ queryKey: KEY })
  const onError = (error: unknown) =>
    toast(error instanceof Error ? humanError(error) : 'Request failed.', 'error')

  const refresh = useMutation({
    mutationFn: client.refresh,
    onSuccess: () => {
      toast('Sync finished.', 'success')
      void invalidate()
    },
    onError,
  })
  const tag = useMutation({
    mutationFn: (input: { source: string; type: string; resource: string }) =>
      client.tag(input.source, input.type, input.resource),
    onSuccess: () => {
      toast('Tagged.', 'success')
      setTagging(false)
      setSearch({ tag_source: undefined, tag_type: undefined })
      void invalidate()
    },
    onError,
  })
  const mute = useMutation({
    mutationFn: (input: { scope: string; reason: string; expiresAt: string | null }) =>
      client.mute(input.scope, input.reason, input.expiresAt),
    onSuccess: (_, input) => {
      toast(`Muted ${input.scope}.`, 'success')
      setMuting(false)
      void invalidate()
    },
    onError,
  })
  const unmute = useMutation({
    mutationFn: (input: { id: string; scope: string }) => client.unmute(input.id),
    onSuccess: (_, input) => {
      toast(`Unmuted ${input.scope} — the check reports again.`, 'success')
      void invalidate()
    },
    onError,
  })
  const grantDrafter = useMutation({
    mutationFn: (row: UnreadableTable) =>
      client.grantDrafter(
        (unreadable.data ?? [])
          .filter((other) => other.package?.id === row.package?.id)
          .map((other) => other.table_id),
      ),
    onSuccess: (_, row) => {
      toast(
        `The drafter can now read “${row.package?.name ?? ''}” — the next sweep drafts its tables.`,
        'success',
      )
      setGranting(null)
      void invalidate()
    },
    onError,
  })
  const resolve = useMutation({
    mutationFn: (input: { id: string; note: string }) => client.resolve(input.id, input.note),
    onSuccess: () => {
      toast('Resolved.', 'success')
      setResolving(null)
      void invalidate()
    },
    onError,
  })

  const findings = useMemo(
    () => (health.data ? healthFindings(health.data) : undefined),
    [health.data],
  )
  const columns = useMemo(
    () =>
      coverageColumns(context.data, (source, domain, cell) =>
        setOpenCell({ source, domain, cell }),
      ),
    [context.data],
  )
  const feedbackSelection: FacetSelection = feedbackStatus ? { status: [feedbackStatus] } : {}

  const search_ = (label: string) => ({
    label,
    placeholder: `${label}…`,
    value: filterText,
    onChange: (value: string) => setSearch({ q: value }),
  })

  const summary = health.data?.coverage_summary
  const view = (() => {
    if (lens === 'coverage') {
      if (needsPostgres(coverage.error)) return postgresNote('Coverage')
      return (
        <IndexSection
          title="Coverage"
          query={coverage}
          toolbarLabel="Search sources"
          search={{ ...search_('Filter sources'), searchText: coverageSearchText }}
          count={{ noun: 'source' }}
          body={{
            columns,
            rowKey: (row) => row.source_id,
            messages: {
              loading: 'Loading coverage…',
              empty: 'No data sources are connected yet — connect one at Sources.',
              nothingFound: 'No matches.',
              failed: failedText('coverage', coverage.error),
            },
          }}
        />
      )
    }
    if (lens === 'health') {
      if (needsPostgres(health.error)) return postgresNote('Health')
      return (
        <>
          <IndexSection
            title="Findings"
            meta={
              summary && (summary.missing_count > 0 || summary.partial_count > 0)
                ? `Coverage: ${summary.missing_count} missing cell(s), ${summary.partial_count} partial — see the Coverage tab.`
                : undefined
            }
            query={{ ...health, data: findings }}
            toolbarLabel="Search findings"
            search={{ ...search_('Filter findings'), searchText: findingSearchText }}
            count={{ noun: 'finding' }}
            body={{
              columns: FINDING_COLUMNS,
              rowKey: (row) => row.id,
              rowActions: (row) =>
                row.href ? <RowActions actions={[{ label: 'Open', href: row.href }]} /> : null,
              messages: {
                loading: 'Loading health…',
                empty: 'No sync failures, disconnected models, or invalid documents.',
                nothingFound: 'No matches.',
                failed: failedText('health', health.error),
              },
            }}
          />
          {isSwitchedOff(unreadable.error) || unreadable.data?.length === 0 ? null : (
            <IndexSection
              title="Tables the auto-draft sweep cannot read"
              meta="The sweep drafts as the semantic-drafter identity, which only reads tables in Data Packages granted to it."
              query={unreadable}
              toolbarLabel="Search tables"
              search={{
                label: 'Filter tables',
                placeholder: 'Filter tables…',
                value: unreadableFilter,
                onChange: setUnreadableFilter,
                searchText: unreadableSearchText,
              }}
              count={{ noun: 'table' }}
              body={{
                columns: UNREADABLE_COLUMNS,
                rowKey: (row) => row.table_id,
                rowActions: (row) => (
                  <RowActions
                    actions={[
                      row.package
                        ? { label: 'Let the drafter read it', onClick: () => setGranting(row) }
                        : { label: 'Add to a Data Package', href: '/admin/data-packages' },
                    ]}
                  />
                ),
                messages: {
                  loading: 'Loading tables…',
                  empty: 'The drafter can read every uncovered table.',
                  nothingFound: 'No matches.',
                  failed: failedText('tables the drafter cannot read', unreadable.error),
                },
              }}
            />
          )}
        </>
      )
    }
    if (lens === 'mute') {
      if (needsPostgres(mutes.error)) return postgresNote('Muting')
      return (
        <IndexSection
          title="Muted checks"
          query={mutes}
          toolbarLabel="Search muted checks"
          search={{ ...search_('Filter muted checks'), searchText: muteSearchText }}
          count={{ noun: 'mute' }}
          body={{
            columns: MUTE_COLUMNS,
            rowKey: (row) => row.id,
            rowActions: (row) => (
              <RowActions
                actions={[
                  {
                    label: 'Unmute',
                    tone: 'danger',
                    disabled: unmute.isPending,
                    onClick: () => unmute.mutate({ id: row.id, scope: row.scope }),
                  },
                ]}
              />
            ),
            messages: {
              loading: 'Loading muted checks…',
              empty: 'Nothing is muted — every check reports.',
              nothingFound: 'No matches.',
              failed: failedText('muted checks', mutes.error),
            },
          }}
        />
      )
    }
    if (needsPostgres(feedback.error)) return postgresNote('Feedback')
    return (
      <IndexSection
        title="Feedback"
        query={feedback}
        toolbarLabel="Search and filter feedback"
        search={{ ...search_('Filter feedback'), searchText: feedbackSearchText }}
        facets={{
          label: 'Filter feedback',
          list: [
            {
              key: 'status',
              label: 'Status',
              values: (item: FeedbackItem) => [item.status],
              options: context.data?.feedback_statuses ?? ['open'],
              single: true,
            },
          ],
          selection: feedbackSelection,
          onChange: (next: FacetSelection) => setSearch({ status: next.status?.[0] ?? 'all' }),
        }}
        count={{ noun: 'report' }}
        body={{
          columns: FEEDBACK_COLUMNS,
          rowKey: (row) => row.id,
          rowActions: (row) =>
            row.status === 'open' ? (
              <RowActions actions={[{ label: 'Resolve', onClick: () => setResolving(row) }]} />
            ) : null,
          messages: {
            loading: 'Loading feedback…',
            empty: `No ${feedbackStatus || ''} reports. Anyone signed in can file one — from chat, the CLI, or an agent.`,
            nothingFound: 'No matches.',
            failed: failedText('feedback', feedback.error),
          },
        }}
      />
    )
  })()

  const sync = context.data?.sync
  const syncNow = () => {
    if (!refresh.isPending) refresh.mutate()
  }
  const syncItem: NoteItem | null =
    sync && sync.last_status === 'error'
      ? {
          id: 'sync-failed',
          tone: 'warn',
          title: 'The last source sync failed',
          detail: syncText(sync),
          action: { label: refresh.isPending ? 'Syncing…' : 'Sync now', onClick: syncNow },
        }
      : sync && syncText(sync) === 'Never synced yet.'
        ? {
            id: 'sync-never',
            tone: 'neutral',
            title: 'Sources have never been synced',
            detail: 'Coverage below is empty until the first sync reads each source.',
            action: { label: refresh.isPending ? 'Syncing…' : 'Sync now', onClick: syncNow },
          }
        : null
  const syncNotice = syncItem ? <Note items={[syncItem]} /> : null

  return (
    <IndexPage
      header={{
        title: 'Semantic layer',
        subtitle:
          'What each connected data source still has — and still lacks — across semantics, metrics, glossary, skills, agents and knowledge.',
        menu: [
          { label: refresh.isPending ? 'Syncing sources…' : 'Sync sources now', onSelect: syncNow },
          { label: 'Sources', href: '/admin/data-sources' },
          { label: 'Ontology builder', href: '/admin/ontology' },
          { label: 'Semantic layer page', href: '/semantic-layer' },
        ],
      }}
      primaryAction={{
        label: 'New',
        menu: [
          { label: 'Tag a resource', onClick: () => setTagging(true) },
          { label: 'Mute a check', onClick: () => setMuting(true) },
        ],
      }}
      tabs={<SectionTabs items={sectionTabsFor(bootstrap, '/admin/semantic-layer')} />}
      views={
        <ViewTabs
          views={[
            { id: 'coverage', label: 'Coverage', href: '/admin/semantic-layer' },
            { id: 'health', label: 'Health', href: '/admin/semantic-layer?tab=health' },
            { id: 'mute', label: 'Mute', href: '/admin/semantic-layer?tab=mute' },
            { id: 'feedback', label: 'Feedback', href: '/admin/semantic-layer?tab=feedback' },
          ]}
          activeId={lens}
          onSelect={(id) =>
            setSearch({ tab: id === 'coverage' ? undefined : (id as Lens), q: undefined })
          }
        />
      }
      notice={syncNotice}
      sections={view}
    >
      <SidePanel
        open={openCell !== null}
        onOpenChange={(open) => {
          if (!open) setOpenCell(null)
        }}
        title={openCell ? `${openCell.domain}` : ''}
        subtitle={openCell ? openCell.source.name || openCell.source.source_id : undefined}
      >
        {openCell ? (
          <>
            <FactList
              facts={[
                { label: 'Status', value: openCell.cell.status },
                { label: 'Detail', value: openCell.cell.detail },
              ]}
            />
            {openCell.cell.action ? (
              <RowActions
                actions={[{ label: openCell.cell.action.label, href: openCell.cell.action.href }]}
              />
            ) : null}
            {openCell.cell.raw && Object.keys(openCell.cell.raw).length > 0 ? (
              <CodeBlock
                id="sl-cell-raw"
                label="Raw coverage"
                code={JSON.stringify(openCell.cell.raw, null, 2)}
              />
            ) : null}
          </>
        ) : null}
      </SidePanel>
      {tagging && context.data ? (
        <TagDialog
          context={context.data}
          initialSource={search.tag_source ?? ''}
          initialType={search.tag_type ?? ''}
          busy={tag.isPending}
          onSubmit={(source, type, resource) => tag.mutate({ source, type, resource })}
          onCancel={() => {
            setTagging(false)
            setSearch({ tag_source: undefined, tag_type: undefined })
          }}
        />
      ) : null}
      {muting && context.data ? (
        <MuteDialog
          context={context.data}
          busy={mute.isPending}
          onSubmit={(scope, reason, expiresAt) => mute.mutate({ scope, reason, expiresAt })}
          onCancel={() => setMuting(false)}
        />
      ) : null}
      {granting?.package ? (
        <ConfirmAction
          open
          tone="primary"
          title={`Let the semantic drafter read “${granting.package.name}”?`}
          body={`Grants the Data Package to the Semantic drafter system group, whose only member is the identity the auto-draft sweep runs as. It can then read all ${granting.package.table_count} table(s) in that package, not only ${granting.name}. Its drafts still wait for review. You can revoke the grant on the Access page.`}
          confirmLabel="Grant"
          busyLabel="Granting…"
          busy={grantDrafter.isPending}
          onCancel={() => setGranting(null)}
          onConfirm={() => grantDrafter.mutate(granting)}
        />
      ) : null}
      {resolving ? (
        <ResolveDialog
          item={resolving}
          busy={resolve.isPending}
          onSubmit={(note) => resolve.mutate({ id: resolving.id, note })}
          onCancel={() => setResolving(null)}
        />
      ) : null}
    </IndexPage>
  )
}
