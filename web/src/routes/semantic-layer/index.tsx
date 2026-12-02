import { AppLink } from '../../patterns/AppLink'
import { createFileRoute } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import { detailBackFor } from '../../bootstrap'
import {
  FilterTabs,
  IndexPage,
  IndexSection,
  Note,
  SidePanel,
  type FacetSelection,
} from '../../patterns'
import { semanticLayerApi } from '../../features/semantic-layer/api'
import {
  layerLists,
  matchCounts,
  catalogHrefFromUrl,
  metricCatalogHref,
  metricSearchText,
  metricName,
  modelSearchText,
  termSearchText,
} from '../../features/semantic-layer/filter'
import {
  LayerSortControl,
  METRIC_COLUMNS,
  MODEL_COLUMNS,
  MetricDetail,
  MetricsEmpty,
  ModelsEmpty,
  JumpButtons,
  nothingFoundMessage,
  TERM_COLUMNS,
  TermDetail,
  TermsEmpty,
  modelCard,
  useTabLabels,
} from '../../features/semantic-layer/parts'
import {
  LAYER_SORTS,
  LAYER_TABS,
  type LayerSearch,
  type LayerTab,
} from '../../features/semantic-layer/types'
import { chatSessionId } from '../../features/semantic-model-overview/links'
import { useValidatedSearch } from '../../useValidatedSearch'

function legacyTab(raw: Record<string, unknown>): LayerTab | undefined {
  const glossary = typeof window !== 'undefined' && window.location.hash === '#glossary'
  if (String(raw.legacy) === '1') return glossary ? 'all_glossary' : 'all_metrics'
  return glossary && raw.tab == null ? 'all_glossary' : undefined
}

function validateSearch(raw: Record<string, unknown>): LayerSearch {
  const tab = LAYER_TABS.find((t) => t === raw.tab) ?? legacyTab(raw)
  const sort = LAYER_SORTS.find((s) => s === raw.sort)
  const q = raw.q == null ? '' : String(raw.q)
  const source_ref = raw.source_ref == null ? '' : String(raw.source_ref)
  const from_chat = chatSessionId(raw.from_chat)
  return {
    ...(tab ? { tab } : {}),
    ...(q ? { q } : {}),
    ...(sort && sort !== 'name_asc' ? { sort } : {}),
    ...(source_ref ? { source_ref } : {}),
    ...(from_chat ? { from_chat } : {}),
  }
}

export const Route = createFileRoute('/semantic-layer/')({
  validateSearch,
  component: SemanticLayerRoute,
})

const LIBRARY_BACK = { href: '/library', label: 'Library' }

function SemanticLayerRoute() {
  const search = validateSearch(useValidatedSearch(Route))
  const navigate = Route.useNavigate()
  const { api, bootstrap } = Route.useRouteContext()
  const tabLabels = useTabLabels()
  const client = useMemo(() => semanticLayerApi(api), [api])
  const [selection, setSelection] = useState<FacetSelection>({})
  const [openKey, setOpenKey] = useState<string | null>(null)

  const list = useQuery({
    queryKey: ['semantic-layer', search.source_ref ?? ''],
    queryFn: () => client.list(search.source_ref),
  })
  const data = list.data
  const governance = data?.metric_governance ?? false
  const tab: LayerTab =
    search.tab === 'all_metrics' && (governance || !data) ? 'models' : (search.tab ?? 'models')
  const [panelTab, setPanelTab] = useState(tab)
  if (panelTab !== tab) {
    setPanelTab(tab)
    setOpenKey(null)
  }
  const q = search.q ?? ''
  const sort = search.sort ?? 'name_asc'
  const lists = useMemo(() => (data ? layerLists(data, sort) : undefined), [data, sort])
  const counts = useMemo(
    () => (lists ? matchCounts(lists, q, selection) : undefined),
    [lists, q, selection],
  )

  const setSearch = (patch: Partial<LayerSearch>, replace = false) =>
    void navigate({
      resetScroll: false,
      search: (prev) => validateSearch({ ...prev, ...patch }),
      replace,
    })

  const openTab = (next: LayerTab) => {
    if (next === 'all_metrics' && governance)
      window.location.assign(metricCatalogHref(data?.facets ?? [], q, selection, search.from_chat))
    else setSearch({ tab: next })
  }
  const redirectToCatalog = search.tab === 'all_metrics' && governance

  useEffect(() => {
    if (redirectToCatalog) window.location.replace(catalogHrefFromUrl(window.location.search))
  }, [redirectToCatalog])

  const back = search.from_chat
    ? {
        href: `/chat?session=${encodeURIComponent(search.from_chat)}`,
        label: 'Back to the conversation',
      }
    : (detailBackFor(bootstrap, '/semantic-layer') ?? LIBRARY_BACK)

  const query = <T,>(rows: T[] | undefined) => ({
    data: rows,
    isPending: list.isPending,
    isError: list.isError,
    error: list.error,
  })
  const failed = list.error ? `Failed to load: ${list.error.message}` : undefined
  const searchProps = <T,>(searchText: (row: T) => string[]) => ({
    label: 'Search definitions',
    placeholder: 'Search definitions…',
    value: q,
    onChange: (value: string) => setSearch({ q: value.trim() ? value : undefined }, true),
    searchText,
  })
  const others = LAYER_TABS.filter((t) => t !== tab && (counts?.[t] ?? 0) > 0).map((t) => ({
    tab: t,
    count: counts?.[t] ?? 0,
  }))
  const nothingFound = nothingFoundMessage(others, tabLabels)
  const jumps =
    others.length > 0 ? (
      <JumpButtons others={others} onJump={openTab} labels={tabLabels} />
    ) : undefined
  const sortControl = (
    <LayerSortControl
      value={sort}
      onChange={(next) => setSearch({ sort: next === 'name_asc' ? undefined : next }, true)}
    />
  )
  const pinned = Boolean(data?.source_filter)
  const openMetric =
    tab === 'all_metrics' ? lists?.metrics.find((m) => `metric:${m.id}` === openKey) : undefined
  const openTerm =
    tab === 'all_glossary' ? lists?.glossary.find((t) => `term:${t.id}` === openKey) : undefined

  const sections =
    tab === 'models' ? (
      <IndexSection
        title={tabLabels.models}
        query={query(lists?.models)}
        search={searchProps(modelSearchText)}
        facets={
          lists && lists.modelFacets.length > 0
            ? { label: 'Filter', list: lists.modelFacets, selection, onChange: setSelection }
            : undefined
        }
        toolbarExtra={sortControl}
        count={{ noun: 'model' }}
        toolbarLabel="Search and filter definitions"
        empty={
          <ModelsEmpty
            isAdmin={bootstrap.user.is_admin}
            canAuthor={data?.can_author_model ?? false}
          />
        }
        nothingFound={nothingFound}
        nothingFoundActions={jumps}
        body={{
          columns: MODEL_COLUMNS,
          rowKey: (m) => m.slug + (m.id ?? ''),
          view: 'cards',
          card: modelCard(pinned),
          messages: { loading: 'Loading…', empty: 'No semantic model available.', failed },
        }}
      />
    ) : tab === 'all_metrics' ? (
      <IndexSection
        title={tabLabels.all_metrics}
        query={query(lists?.metrics)}
        search={searchProps(metricSearchText)}
        facets={
          lists && lists.metricFacets.length > 0
            ? { label: 'Filter', list: lists.metricFacets, selection, onChange: setSelection }
            : undefined
        }
        toolbarExtra={sortControl}
        count={{ noun: 'metric' }}
        toolbarLabel="Search and filter definitions"
        empty={<MetricsEmpty hasModels={(data?.models.length ?? 0) > 0} />}
        nothingFound={nothingFound}
        nothingFoundActions={jumps}
        body={{
          columns: METRIC_COLUMNS,
          rowKey: (m) => `metric:${m.id}`,
          selectedKey: openKey,
          onRowActivate: (m) => setOpenKey(`metric:${m.id}`),
          messages: { loading: 'Loading…', empty: 'No metrics registered yet.', failed },
        }}
      />
    ) : (
      <IndexSection
        title={tabLabels.all_glossary}
        meta={data?.glossary_count_label}
        query={query(lists?.glossary)}
        search={searchProps(termSearchText)}
        facets={
          lists && lists.termFacets.length > 0
            ? { label: 'Filter', list: lists.termFacets, selection, onChange: setSelection }
            : undefined
        }
        toolbarExtra={sortControl}
        count={{ noun: 'term' }}
        toolbarLabel="Search and filter definitions"
        empty={<TermsEmpty />}
        nothingFound={nothingFound}
        nothingFoundActions={jumps}
        body={{
          columns: TERM_COLUMNS,
          rowKey: (t) => `term:${t.id}`,
          selectedKey: openKey,
          onRowActivate: (t) => setOpenKey(`term:${t.id}`),
          messages: { loading: 'Loading…', empty: 'No glossary terms yet.', failed },
        }}
      />
    )

  return (
    <IndexPage
      header={{
        title: 'Semantic layer',
        subtitle:
          'The words and numbers your organization has agreed on — what counts as revenue, what an active account is. Your agents answer with them.',
        back,
      }}
      primaryAction={
        data?.can_author_model && data.models.length > 0
          ? { label: 'New model', href: '/semantic-layer/new' }
          : undefined
      }
      tabs={
        <>
          <FilterTabs
            label="Semantic layer"
            tabs={LAYER_TABS.map((t) => ({ value: t, label: tabLabels[t], count: counts?.[t] }))}
            value={tab}
            onChange={(value) => {
              const next = LAYER_TABS.find((t) => t === value)
              if (next) openTab(next)
            }}
          />
          {governance && (
            <p style={{ margin: '8px 0 0', fontSize: 13 }}>
              <AppLink href="/certified-queries">Certified queries &rarr;</AppLink>
            </p>
          )}
        </>
      }
      notice={
        data?.source_filter ? (
          <Note
            tone="neutral"
            action={{
              label: 'Clear',
              onClick: () => setSearch({ source_ref: undefined, tab: 'models' }),
            }}
          >
            Showing models from <strong>{data.source_filter.name}</strong>
          </Note>
        ) : undefined
      }
      sections={sections}
    >
      <SidePanel
        open={openMetric !== undefined || openTerm !== undefined}
        onOpenChange={(open) => !open && setOpenKey(null)}
        title={openMetric ? metricName(openMetric) : (openTerm?.term ?? '')}
        subtitle={openMetric?.defined_in_label ?? openTerm?.defined_in_label}
      >
        {openMetric && <MetricDetail metric={openMetric} />}
        {openTerm && (
          <TermDetail
            term={openTerm}
            onTerm={(label) => {
              setOpenKey(null)
              setSearch({ q: label }, true)
            }}
          />
        )}
      </SidePanel>
    </IndexPage>
  )
}
