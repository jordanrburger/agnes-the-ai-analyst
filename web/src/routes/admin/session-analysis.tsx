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
import {
  rowKey,
  useConversationFilters,
  useConversations,
} from '../../features/admin-session-analysis/conversations'
import { ConversationPanel } from '../../features/admin-session-analysis/detail'
import type { CategoryOrdering } from '../../features/admin-session-analysis/overview'
import { PromptDialog } from '../../features/admin-session-analysis/prompt'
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
import { TopicPanel, useTopics } from '../../features/admin-session-analysis/topics'
import { DetailPage, StateView } from '../../patterns'
import { toast } from '../../patterns/toast'

function needsPostgres(error: unknown): boolean {
  return error instanceof ApiError && error.status === 501
}

export const Route = createFileRoute('/admin/session-analysis')({
  validateSearch,
  component: SessionAnalysisRoute,
})

function SessionAnalysisRoute() {
  const search = Route.useSearch()
  const resolved = resolve(search)
  const navigate = Route.useNavigate()
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => sessionAnalysisApi(api), [api])
  const queryClient = useQueryClient()
  const currentList = listKey(search)
  const [opened, setOpened] = useState<{ list: string; row: FacetRow } | null>(null)
  const openRow = opened && opened.list === currentList ? opened.row : null
  const [openTopic, setOpenTopic] = useState<Topic | null>(null)
  const [prompt, setPrompt] = useState(false)

  const summary = useQuery({
    queryKey: ['admin-session-analysis', 'summary', resolved.days, resolved.corpus],
    queryFn: () => client.summary(resolved.days, resolved.corpus),
    placeholderData: keepPreviousData,
    retry: (failures, error) => !needsPostgres(error) && failures < 1,
  })
  const status = useQuery({
    queryKey: ['admin-session-analysis', 'status'],
    queryFn: () => client.status(),
  })
  const topics = useTopics(client)
  const audit = useAudit(client, resolved.days, resolved.corpus, resolved.view === 'audit')

  useEffect(() => {
    document.title = `Session analysis — ${bootstrap.instance.name}`
  }, [bootstrap.instance.name])

  const setSearch = useCallback(
    (patch: SaSearch) =>
      void navigate({
        search: (prev) => {
          const next: Record<string, unknown> = { ...prev, ...patch }
          for (const key of Object.keys(next)) if (next[key] === undefined) delete next[key]
          return next as SaSearch
        },
        replace: true,
        resetScroll: false,
      }),
    [navigate],
  )
  const filters = useConversationFilters(search, summary.data, setSearch)
  const conversations = useConversations(client, search)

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
    onRun: () => run.mutate(),
    onPrompt: () => setPrompt(true),
    filters,
    conversations,
    audit,
    topics,
    openKey: openRow ? rowKey(openRow) : null,
    onOpen,
    openTopic: openTopic?.topic_id ?? null,
    onOpenTopic: setOpenTopic,
    categoryTerm: search.q ?? '',
    setCategoryTerm: (term: string) => setSearch({ q: term || undefined }),
    ordering: search.order ?? 'total',
    setOrdering: (next: CategoryOrdering) =>
      setSearch({ order: next === 'total' ? undefined : next }),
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
        <StateView
          state="failed"
          message={
            needsPostgres(summary.error)
              ? 'Session analysis needs the Postgres app-state backend; this instance runs on DuckDB.'
              : 'Failed to load session analysis.'
          }
        />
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
      <PromptDialog client={client} open={prompt} onClose={() => setPrompt(false)} />
    </DetailPage>
  )
}
