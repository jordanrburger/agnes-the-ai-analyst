import { createFileRoute } from '@tanstack/react-router'
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import { toast } from '../../../patterns/toast'
import { ConfirmAction, IndexPage, Note, SectionTabs } from '../../../patterns'
import { semanticOverviewApi } from '../../../features/semantic-model-overview/api'
import {
  modelActions,
  modelBadges,
  modelNotice,
} from '../../../features/semantic-model-overview/header'
import { chatSessionId, tabHref } from '../../../features/semantic-model-overview/links'
import {
  DATASET_COLUMNS_WITH_TABLE,
  TAB_COLUMNS,
  overviewRows,
} from '../../../features/semantic-model-overview/rows'
import { DatasetTablePicker } from '../../../features/semantic-model-overview/DatasetTablePicker'
import {
  OVERVIEW_TABS,
  TAB_LABELS,
  TAB_NOUNS,
  type OverviewSearch,
  type OverviewTab,
  type PendingAction,
} from '../../../features/semantic-model-overview/types'
import { knowledgeNav } from '../../../features/knowledge/KnowledgeNav'
import { useKnowledgeBack } from '../../../features/knowledge/tabs'
import { humanError } from '../../../api/errorMessages'
import { useValidatedSearch } from '../../../useValidatedSearch'

function validateSearch(raw: Record<string, unknown>): OverviewSearch {
  const tab = OVERVIEW_TABS.find((t) => t === raw.tab)
  const q = raw.q == null ? '' : String(raw.q)
  const model_id = raw.model_id == null ? '' : String(raw.model_id)
  const from_chat = chatSessionId(raw.from_chat)
  return {
    ...(tab ? { tab } : {}),
    ...(q ? { q } : {}),
    ...(model_id ? { model_id } : {}),
    ...(from_chat ? { from_chat } : {}),
  }
}

export const Route = createFileRoute('/semantic-layer/$slug/')({
  validateSearch,
  component: SemanticModelOverviewRoute,
})

function SemanticModelOverviewRoute() {
  const definitionsBack = useKnowledgeBack('models', '/semantic-layer', 'Semantic layer')
  const { slug } = Route.useParams()
  const search = validateSearch(useValidatedSearch(Route))
  const navigate = Route.useNavigate()
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => semanticOverviewApi(api), [api])
  const queryClient = useQueryClient()
  const [pending, setPending] = useState<PendingAction>(null)
  const [linking, setLinking] = useState<string | null>(null)
  const [unlinking, setUnlinking] = useState<string | null>(null)

  const tab: OverviewTab = search.tab ?? 'datasets'
  const q = search.q ?? ''
  const key = ['semantic-overview', slug, tab, q, search.model_id ?? ''] as const

  const overview = useQuery({
    queryKey: key,
    queryFn: () => client.get(slug, { tab, q: q || undefined, model_id: search.model_id }),
    placeholderData: keepPreviousData,
  })
  const data = overview.data

  useEffect(() => {
    if (data) {
      document.title = `${data.model_name} — Semantic layer — ${bootstrap.instance.name}`
    }
  }, [data, bootstrap.instance.name])

  const modelRef = data?.model_id ?? slug
  const refresh = () => queryClient.invalidateQueries({ queryKey: ['semantic-overview', slug] })
  const detach = useMutation({
    mutationFn: () => client.detach(modelRef),
    onSuccess: () => {
      setPending(null)
      toast('Model detached', 'success')
      return refresh()
    },
    onError: (e: Error) => toast(humanError(e), 'error'),
  })
  const reattach = useMutation({
    mutationFn: () => client.reattach(modelRef),
    onSuccess: () => {
      setPending(null)
      toast('Model re-attached', 'success')
      return refresh()
    },
    onError: (e: Error) => toast(humanError(e), 'error'),
  })

  const unlink = useMutation({
    mutationFn: (dataset: string) => client.unlinkDataset(modelRef, dataset),
    onSuccess: () => {
      setUnlinking(null)
      toast('Link removed', 'success')
      return refresh()
    },
    onError: (e: Error) => toast(humanError(e), 'error'),
  })
  const registry = useQuery({
    queryKey: ['semantic-registry-tables'],
    queryFn: () => client.registryTables(),
    enabled: linking !== null,
  })

  const isAdmin = bootstrap.user.is_admin
  const linkActions = useMemo(
    () =>
      isAdmin && data?.dataset_links_enabled
        ? { link: setLinking, unlink: setUnlinking }
        : undefined,
    [isAdmin, data?.dataset_links_enabled],
  )
  const rows = useMemo(
    () => (data ? overviewRows(data, search.model_id, linkActions) : undefined),
    [data, search.model_id, linkActions],
  )
  const shown: OverviewTab = OVERVIEW_TABS.find((t) => t === data?.active_tab) ?? tab
  const noun = TAB_NOUNS[shown]
  const tabsCount = data?.counts
  const emptyMessage =
    q.trim() && tabsCount && tabsCount[shown] > 0
      ? `No ${noun} match “${q.trim()}”.`
      : `No ${noun}.`

  const actions =
    data && !overview.isPlaceholderData ? modelActions(data, isAdmin, setPending) : undefined

  const back = search.from_chat
    ? {
        href: `/chat?session=${encodeURIComponent(search.from_chat)}`,
        label: 'Conversation',
      }
    : definitionsBack

  return (
    <IndexPage
      nav={knowledgeNav(api, bootstrap)}
      header={{
        title: data?.model_name ?? slug,
        subtitle: data?.description ?? undefined,
        back,
        badges: data ? modelBadges(data) : undefined,
        actions,
      }}
      tabs={
        <SectionTabs
          items={OVERVIEW_TABS.map((t) => ({
            label: data ? `${TAB_LABELS[t]} (${data.counts[t]})` : TAB_LABELS[t],
            href: tabHref(slug, t, search),
            active: t === tab,
          }))}
          onSelect={(selected) => {
            const next = OVERVIEW_TABS.find((t) => tabHref(slug, t, search) === selected.href)
            if (next) {
              void navigate({
                resetScroll: false,
                search: (prev) => validateSearch({ ...prev, tab: next, q: undefined }),
              })
            }
          }}
        />
      }
      notice={data ? modelNotice(data, isAdmin) : undefined}
      query={{
        data: rows,
        isPending: overview.isPending,
        isError: overview.isError,
        error: overview.error,
      }}
      search={{
        label: `Filter ${tab}`,
        placeholder: `Filter ${tab}…`,
        value: q,
        onChange: (value) =>
          void navigate({
            resetScroll: false,
            search: (prev) => validateSearch({ ...prev, q: value.trim() ? value : undefined }),
            replace: true,
          }),
        server: true,
      }}
      body={{
        columns:
          shown === 'datasets' && data?.dataset_links_enabled
            ? DATASET_COLUMNS_WITH_TABLE
            : TAB_COLUMNS[shown],
        rowKey: (row) => row.key,
        messages: {
          loading: 'Loading…',
          empty: emptyMessage,
          nothingFound: emptyMessage,
          failed: overview.error ? `Failed to load: ${overview.error.message}` : undefined,
        },
        footer: (
          <>
            {shown === 'constraints' && rows && rows.length > 0 && (
              <p className="tw:mt-3 tw:text-xs tw:text-muted-foreground">
                Only <code>required_filter</code> constraints are statically checkable today — an
                error-severity constraint of any other type is advisory only, exactly like a
                warning, until <code>validate-query</code> gains a checker for it.
              </p>
            )}
            {shown === 'relationships' && (data?.import_notes?.length ?? 0) > 0 && (
              <div className="tw:mt-3">
                <Note tone="neutral">
                  <ul>
                    {data?.import_notes.map((note, i) => (
                      <li key={i}>{note}</li>
                    ))}
                  </ul>
                </Note>
              </div>
            )}
          </>
        ),
      }}
    >
      <ConfirmAction
        open={pending === 'detach'}
        title="Detach this model?"
        body="Sync will stop overwriting it until you re-attach."
        confirmLabel="Detach"
        tone="primary"
        busy={detach.isPending}
        onCancel={() => setPending(null)}
        onConfirm={() => detach.mutate()}
      />
      <ConfirmAction
        open={unlinking !== null}
        title="Remove this link?"
        body={`“${unlinking ?? ''}” goes back to the automatic match. If none matches, it is shown as unmapped and the agent will not know where its data lives.`}
        confirmLabel="Remove link"
        tone="danger"
        busy={unlink.isPending}
        onCancel={() => setUnlinking(null)}
        onConfirm={() => unlinking && unlink.mutate(unlinking)}
      />
      <DatasetTablePicker
        dataset={linking}
        tables={registry.data ?? []}
        loadFailed={registry.isError}
        onLink={async (tableId) => {
          if (!linking) return
          await client.linkDataset(modelRef, linking, tableId)
          setLinking(null)
          toast('Dataset linked to the table', 'success')
          await refresh()
        }}
        onDismiss={() => setLinking(null)}
      />
      <ConfirmAction
        open={pending === 'reattach'}
        title="Re-attach this model?"
        body="Your local edits will be replaced by the source's version at the next sync."
        confirmLabel="Re-attach"
        busy={reattach.isPending}
        onCancel={() => setPending(null)}
        onConfirm={() => reattach.mutate()}
      />
    </IndexPage>
  )
}
