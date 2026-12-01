import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useCallback, useEffect, useMemo, useState } from 'react'
import { ApiError, errorDetail } from '../../api/errors'
import {
  sessionAnalysisApi,
  type FacetRow,
  type Summary,
  type Topic,
} from '../../features/admin-session-analysis/api'
import { useAudit } from '../../features/admin-session-analysis/audit'
import { useSensitivity } from '../../features/admin-session-analysis/sensitivity'
import {
  rowKey,
  useAudienceFilters,
  useConversationFilters,
  useConversations,
} from '../../features/admin-session-analysis/conversations'
import { ConversationPanel } from '../../features/admin-session-analysis/detail'
import type { CategoryOrdering } from '../../features/admin-session-analysis/overview'
import { useAttentionFindings } from '../../features/admin-session-analysis/attention'
import { reviewRoles, topicFindingsOn } from '../../features/improvement/paths'
import { PromptDialog } from '../../features/admin-session-analysis/prompt'
import { RunConfirm } from '../../features/admin-session-analysis/run'
import {
  listKey,
  resolve,
  validateSearch,
  type SaSearch,
} from '../../features/admin-session-analysis/search'
import {
  sessionAnalysisHeader,
  sessionAnalysisNotes,
  sessionAnalysisSections,
  type PageContext,
} from '../../features/admin-session-analysis/sections'
import {
  changesRange,
  indexTree,
  NodePanel,
  useTaxonomy,
  useTaxonomyEvents,
} from '../../features/admin-session-analysis/taxonomy'
import { TopicPanel, useTopics } from '../../features/admin-session-analysis/topics'
import { useHistory, useSnapshots } from '../../features/admin-session-analysis/history'
import { DetailPage, LoadFailed, StateView } from '../../patterns'
import { toast } from '../../patterns/toast'
import { useUrlSearchTerm } from '../../patterns/listState'
import { useValidatedSearch } from '../../useValidatedSearch'

function needsPostgres(error: unknown): boolean {
  return error instanceof ApiError && error.status === 501
}

export const Route = createFileRoute('/admin/session-analysis')({
  validateSearch,
  component: SessionAnalysisRoute,
})

function SessionAnalysisRoute() {
  const search = useValidatedSearch(Route)
  const navigate = Route.useNavigate()
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => sessionAnalysisApi(api), [api])
  const queryClient = useQueryClient()
  const [opened, setOpened] = useState<{ list: string; row: FacetRow } | null>(null)
  const [openTopic, setOpenTopic] = useState<Topic | null>(null)
  const [prompt, setPrompt] = useState(false)
  const [confirmingRun, setConfirmingRun] = useState(false)
  const { term: changesTerm, setTerm: setChangesTerm } = useUrlSearchTerm('changes_q', {
    search: { q: search.changes_q },
  })

  const status = useQuery({
    queryKey: ['admin-session-analysis', 'status'],
    queryFn: () => client.status(),
  })
  const resolved = resolve(search)
  const currentList = listKey(search)
  const openRow = opened && opened.list === currentList ? opened.row : null

  const summary = useQuery({
    queryKey: [
      'admin-session-analysis',
      'summary',
      resolved.days,
      resolved.corpus,
      search.started,
      search.person,
      search.agent,
    ],
    queryFn: () =>
      client.summary(resolved.days, resolved.corpus, {
        started_by: search.started,
        user_id: search.person,
        agent_id: search.agent,
      }),
    placeholderData: keepPreviousData,
    retry: (failures, error) => !needsPostgres(error) && failures < 1,
  })
  const topics = useTopics(client)
  const needsAttention = resolved.view === 'overview'
  const findingsOn = topicFindingsOn(bootstrap)
  const attentionFindings = useAttentionFindings(client, needsAttention && findingsOn)
  const hierarchy = status.data?.hierarchy ?? false
  const overview = resolved.view === 'overview'
  const taxonomy = useTaxonomy(client, resolved.days, resolved.range, hierarchy)
  const history = useHistory(client, resolved.range, overview)
  const snapshots = useSnapshots(client, overview)
  const index = useMemo(() => (taxonomy.data ? indexTree(taxonomy.data) : null), [taxonomy.data])
  const range = changesRange(search)
  const changes = useTaxonomyEvents(client, range, hierarchy && overview)
  const audit = useAudit(client, resolved.days, resolved.corpus, resolved.view === 'audit')
  const sensitivity = useSensitivity(client, resolved.days, resolved.view === 'sensitivity')

  useEffect(() => {
    document.title = `Session analysis — ${bootstrap.instance.name}`
  }, [bootstrap.instance.name])

  const setSearch = useCallback(
    (patch: SaSearch) =>
      void navigate({
        search: (prev) => {
          const next: Record<string, unknown> = { ...prev, ...patch }
          if (!('page' in patch)) delete next.page
          for (const key of Object.keys(next)) if (next[key] === undefined) delete next[key]
          return next as SaSearch
        },
        replace: true,
        resetScroll: false,
      }),
    [navigate],
  )
  const filters = useConversationFilters(
    search,
    summary.data,
    setSearch,
    hierarchy ? taxonomy.data : undefined,
  )
  const audience = useAudienceFilters(search, summary.data, setSearch)
  const conversations = useConversations(client, search, hierarchy)

  const run = useMutation({
    mutationFn: () => client.run(),
    onSuccess: (result) => {
      const skipped = result.detail
        .filter((item) => item.reason)
        .map((item) => `${item.corpus}: ${item.reason}`)
      const started = result.started.join(' + ') || 'nothing'
      if (skipped.length) toast.warning(`Ran: ${started}.`, { description: skipped.join('; ') })
      else toast.success(`Ran: ${started}.`)
      void queryClient.invalidateQueries({ queryKey: ['admin-session-analysis'] })
    },
    onError: (error) => toast.error(`Could not start: ${errorDetail(error)}`),
  })

  const onOpen = useCallback(
    (row: FacetRow) => setOpened({ list: currentList, row }),
    [currentList],
  )
  const ctx: PageContext = {
    client,
    search,
    resolved,
    setSearch,
    status: status.data,
    running: run.isPending,
    onRun: () => setConfirmingRun(true),
    onPrompt: () => setPrompt(true),
    filters,
    audience,
    conversations,
    audit,
    sensitivity,
    topics,
    openKey: openRow ? rowKey(openRow) : null,
    onOpen,
    openTopic: openTopic?.topic_id ?? null,
    onOpenTopic: setOpenTopic,
    categoryTerm: search.find ?? '',
    setCategoryTerm: (term: string) => setSearch({ find: term || undefined }),
    ordering: search.order ?? 'total',
    setOrdering: (next: CategoryOrdering) =>
      setSearch({ order: next === 'total' ? undefined : next }),
    hierarchy,
    attention: needsAttention
      ? {
          findings: attentionFindings.data,
          findingsOn: findingsOn && !attentionFindings.isError,
          roles: reviewRoles(bootstrap),
        }
      : null,
    taxonomy,
    history,
    snapshots,
    index,
    openNode: search.node ?? null,
    onOpenNode: (nodeId: string) => setSearch({ node: nodeId }),
    changes: {
      range,
      onRange: (next) =>
        setSearch({ since: next.since || undefined, until: next.until || undefined }),
      term: changesTerm,
      setTerm: setChangesTerm,
      query: changes,
    },
  }

  return (
    <DetailPage<Summary>
      query={summary}
      header={() => sessionAnalysisHeader(ctx)}
      notes={(data) => sessionAnalysisNotes(data, status.data)}
      sections={(data) => sessionAnalysisSections(data, ctx)}
      wide
      loading="Loading session analysis…"
      failed={
        needsPostgres(summary.error) ? (
          <StateView
            state="blocked"
            message="Session analysis needs the Postgres app-state backend; this instance runs on DuckDB."
          />
        ) : (
          <LoadFailed what="session analysis" query={summary} />
        )
      }
      notFound={<StateView state="not_found" message="Session analysis is not available." />}
    >
      <ConversationPanel
        client={client}
        row={openRow}
        onClose={() => setOpened(null)}
        onRefreshed={onOpen}
      />
      <TopicPanel client={client} topic={openTopic} onClose={() => setOpenTopic(null)} />
      {hierarchy && (
        <NodePanel
          client={client}
          index={index}
          nodeId={search.node ?? null}
          days={resolved.days}
          search={search}
          onOpen={(nodeId) => setSearch({ node: nodeId })}
          onClose={() => setSearch({ node: undefined })}
        />
      )}
      <PromptDialog client={client} open={prompt} onClose={() => setPrompt(false)} />
      <RunConfirm
        client={client}
        status={status.data}
        open={confirmingRun}
        onCancel={() => setConfirmingRun(false)}
        onConfirm={() => {
          setConfirmingRun(false)
          run.mutate()
        }}
      />
    </DetailPage>
  )
}
