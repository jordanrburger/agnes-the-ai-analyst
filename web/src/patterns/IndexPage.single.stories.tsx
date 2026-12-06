import { Button, SearchInput } from '@keboola/design'
import { Eye, Share2, Star } from '@keboola/design/icons'
import type { Meta, StoryObj } from '@storybook/react-vite'
import { useRef, useState } from 'react'
import { expect, userEvent, within } from 'storybook/test'
import { IndexPage, type IndexAside, type IndexViewsModel } from '.'
import type { DisplayLayout } from './DisplayMenu'
import { appliedCount, type FacetSelection } from './facets'
import { DATASET_FACETS, DATASETS, formatRows, type Dataset } from './fixtures/catalog'
import { loaded } from './fixtures/archetypes'
import type { IndexDisplay } from './indexDisplay'
import { useSavedViews, useViewDrafts } from './savedViews'
import { matchesAllTerms } from './quickFilter'

interface Search {
  sel: FacetSelection
}

interface Display {
  grouping: string
  ordering: string
}

const DEFAULT_DISPLAY: Display = { grouping: 'none', ordering: 'name' }

const TABS = [
  { id: 'all', label: 'All datasets', lede: 'Every dataset you can open.', href: '#all' },
  { id: 'mine', label: 'Mine', lede: 'Datasets you own.', href: '#mine' },
]

const PLACES = [
  {
    id: 'trash',
    label: 'Trash',
    lede: 'Removed datasets stay here for 30 days.',
    hint: 'Removed datasets',
    icon: <Star aria-hidden size={16} />,
    href: '#trash',
  },
]

const columnsFor = (onOpen?: (d: Dataset) => void) => [
  {
    id: 'name',
    header: 'Name',
    cell: (d: Dataset) => (
      <a
        className="index-page__name"
        href="#"
        data-card-title=""
        onClick={(event) => {
          event.preventDefault()
          onOpen?.(d)
        }}
      >
        {d.name}
      </a>
    ),
  },
  { id: 'domain', header: 'Domain', cell: (d: Dataset) => d.domain },
  { id: 'owner', header: 'Owner', cell: (d: Dataset) => d.owner, compact: 'hide' as const },
  { id: 'mode', header: 'Query mode', cell: (d: Dataset) => d.mode },
  {
    id: 'rows',
    header: 'Rows',
    className: 'num',
    headClassName: 'num',
    cell: (d: Dataset) => formatRows(d.rows),
    compact: 'hide' as const,
  },
]

const COLUMNS = columnsFor()

const MESSAGES = {
  loading: 'Loading datasets…',
  empty: 'No datasets yet.',
  failed: 'Could not load datasets.',
}

const searchText = (d: Dataset) => [d.name, d.owner, d.domain]

function useDisplay(): [IndexDisplay<Dataset>, Display, (next: Display) => void] {
  const [display, setDisplay] = useState<Display>(DEFAULT_DISPLAY)
  const [layout, setLayout] = useState<DisplayLayout>('list')
  const api: IndexDisplay<Dataset> = {
    layout: { value: layout, onChange: setLayout },
    grouping: {
      items: [
        { id: 'none', label: 'No grouping' },
        { id: 'domain', label: 'Domain', groupOf: (d) => d.domain, order: ['Sales', 'Marketing'] },
        { id: 'mode', label: 'Query mode', groupOf: (d) => d.mode },
      ],
      value: display.grouping,
      onChange: (grouping) => setDisplay({ ...display, grouping }),
    },
    ordering: {
      items: [
        { id: 'name', label: 'Name', compare: (a, b) => a.name.localeCompare(b.name) },
        { id: 'rows', label: 'Rows', compare: (a, b) => b.rows - a.rows },
      ],
      value: display.ordering,
      onChange: (ordering) => setDisplay({ ...display, ordering }),
    },
  }
  return [api, display, setDisplay]
}

function Datasets({
  initialSelection = {},
  initialSearch = '',
  withViews = false,
  grouped = false,
  withAside = false,
}: {
  initialSelection?: FacetSelection
  initialSearch?: string
  withViews?: boolean
  grouped?: boolean
  withAside?: boolean
}) {
  const [q, setQ] = useState(initialSearch)
  const [selection, setSelection] = useState<FacetSelection>(initialSelection)
  const [activeId, setActiveId] = useState<string | null>('all')
  const [placeId, setPlaceId] = useState<string | null>(null)
  const [selected, setSelected] = useState<string | null>(null)
  const [display, baseDisplay, setBaseDisplay] = useDisplay()
  const store = useSavedViews<Search, Display>({
    storageKey: 'story.datasets.views',
    parse: ({ search, display: d }) => ({
      search: { sel: ((search as Search | undefined)?.sel ?? {}) as FacetSelection },
      display: { ...DEFAULT_DISPLAY, ...(d as Partial<Display> | undefined) },
    }),
    viewSearch: (s) => s,
  })
  const drafts = useViewDrafts<Search, Display>({
    views: store.views,
    activeId: activeId ?? undefined,
    search: { sel: selection },
    baseDisplay,
    onBaseDisplay: setBaseDisplay,
    viewSearch: (s) => s,
    sameSearch: (a, b) => JSON.stringify(a.sel) === JSON.stringify(b.sel),
    sameDisplay: (a, b) => a.grouping === b.grouping && a.ordering === b.ordering,
    defaultChanged: (s, d) =>
      appliedCount(s.sel) > 0 || d.grouping !== 'none' || d.ordering !== 'name',
  })
  const shownDisplay: IndexDisplay<Dataset> = {
    ...display,
    grouping: display.grouping && {
      ...display.grouping,
      value: grouped && drafts.display.grouping === 'none' ? 'domain' : drafts.display.grouping,
      onChange: (grouping) => drafts.setDisplay({ ...drafts.display, grouping }),
    },
    ordering: display.ordering && {
      ...display.ordering,
      value: drafts.display.ordering,
      onChange: (ordering) => drafts.setDisplay({ ...drafts.display, ordering }),
    },
  }
  const viewsModel: IndexViewsModel | undefined = withViews
    ? {
        tabs: TABS.map((t) => ({ ...t, count: t.id === 'all' ? DATASETS.length : 4 })),
        places: PLACES,
        activeId,
        activePlaceId: placeId,
        onSelect: (id, kind) => {
          drafts.leaveView()
          if (kind === 'place') {
            setActiveId(null)
            setPlaceId(id)
            return
          }
          setPlaceId(null)
          setActiveId(id)
          setSelection(
            drafts.draftSearch(id)?.sel ?? store.views.find((v) => v.id === id)?.search.sel ?? {},
          )
        },
        saved: {
          views: store.views.map((v) => ({
            id: v.id,
            name: v.name,
            description: v.description,
            href: `#${v.id}`,
          })),
          changedIds: drafts.changedIds,
          changed: drafts.viewChanged,
          onCreate: (draft) => {
            const { view } = store.create(draft, { sel: selection }, drafts.display)
            setActiveId(view.id)
          },
          onUpdate: (id, draft) => {
            store.update(id, { ...draft, search: { sel: selection }, display: drafts.display })
            drafts.clearDraft(id)
          },
          onReset: () => {
            if (!drafts.activeView) return
            drafts.clearDraft(drafts.activeView.id)
            setSelection(drafts.activeView.search.sel)
          },
          onDelete: (id) => {
            store.remove(id)
            setActiveId('all')
          },
        },
      }
    : undefined
  const aside: IndexAside | undefined = withAside
    ? {
        open: selected !== null,
        label: 'Dataset details',
        onClose: () => setSelected(null),
        title: DATASETS.find((d) => d.id === selected)?.name ?? '',
        subtitle: 'Dataset',
        bar: {
          buttons: (
            <Button type="button" variant="secondary" size="small">
              Share
            </Button>
          ),
          icons: (
            <Button type="button" variant="invisible" size="small" aria-label="Watch">
              <Eye aria-hidden size={16} />
            </Button>
          ),
          menu: [{ label: 'Copy link' }, { label: 'Move to trash', danger: true }],
          fullPage: { href: '#full', label: 'Open full page' },
        },
        content: <p>{DATASETS.find((d) => d.id === selected)?.owner}</p>,
      }
    : undefined
  return (
    <IndexPage<Dataset>
      header={{ title: 'Datasets', count: withViews ? 'auto' : undefined }}
      viewsModel={viewsModel}
      query={loaded(DATASETS)}
      search={{
        label: 'Search datasets',
        placeholder: 'Search datasets',
        value: q,
        onChange: setQ,
        searchText,
      }}
      facets={{
        label: 'Filter datasets',
        list: DATASET_FACETS,
        selection,
        onChange: setSelection,
        noun: 'dataset',
      }}
      display={withViews || grouped ? shownDisplay : undefined}
      aside={aside}
      body={{
        columns: columnsFor((d) => setSelected(d.id)),
        rowKey: (d) => d.id,
        messages: MESSAGES,
        selectedKey: selected,
        onRowActivate: withAside ? (d) => setSelected(d.id) : undefined,
        rowActions: {
          quick: (d) => (
            <Button type="button" variant="invisible" size="small" aria-label={`Share ${d.name}`}>
              <Share2 aria-hidden size={16} />
            </Button>
          ),
          menu: () => [{ label: 'Open' }, { label: 'Move to trash', danger: true }],
          label: (d) => `Actions for ${d.name}`,
        },
      }}
    />
  )
}

const meta = {
  title: 'Archetypes/IndexPage/Single list',
  component: Datasets,
  parameters: { chrome: 'admin', layout: 'fullscreen' },
} satisfies Meta<typeof Datasets>

export default meta
type Story = StoryObj<typeof meta>

export const ViewsPlacesAndSavedViews: Story = {
  args: { withViews: true },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await expect(canvas.getByRole('heading', { name: /All datasets/ })).toBeVisible()
    await userEvent.click(canvas.getByRole('link', { name: /Mine/ }))
    await expect(canvas.getByRole('heading', { name: /Mine/ })).toBeVisible()
    await userEvent.click(canvas.getByRole('link', { name: 'Trash' }))
    await expect(canvas.getByRole('heading', { name: /Trash/ })).toBeVisible()
  },
}

export const FilterBar: Story = {
  args: { withViews: true, initialSelection: { domain: ['Sales'] } },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await expect(canvas.getByRole('button', { name: 'Save as view' })).toBeVisible()
    await expect(canvas.getByRole('heading', { name: /2 of 8/ })).toBeVisible()
  },
}

export const GroupedDisplay: Story = {
  args: { withViews: true, grouped: true },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await expect(canvas.getByRole('button', { name: /Sales/ })).toBeVisible()
  },
}

export const NothingFoundWithSuggestion: Story = {
  args: { initialSelection: { domain: ['Sales'], mode: ['remote'] } },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await expect(canvas.getByText(/Nothing matches these filters/)).toBeVisible()
    await expect(canvas.getByRole('button', { name: /Remove/ })).toBeVisible()
    await expect(canvas.getByRole('button', { name: 'Clear all filters' })).toBeVisible()
  },
}

export const DockedDetailsWithActionBar: Story = {
  args: { withAside: true },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await userEvent.click(canvas.getByRole('link', { name: 'Sales orders' }))
    await expect(
      await within(document.body).findByRole('link', { name: 'Open full page' }),
    ).toBeVisible()
  },
}

const MANY: Dataset[] = Array.from({ length: 60 }, (_, i) => {
  const base = DATASETS[i % DATASETS.length]!
  return { ...base, id: `${base.id}_${i}`, name: `${base.name} ${i + 1}` }
})

const PAGE = 20

function ServerSearchHost() {
  const [q, setQ] = useState('')
  const [loadedCount, setLoadedCount] = useState(PAGE)
  const found = MANY.filter((d) => matchesAllTerms(searchText(d), q))
  const rows = found.slice(0, loadedCount)
  return (
    <IndexPage<Dataset>
      header={{ title: 'Datasets', count: 'auto' }}
      query={{
        data: rows,
        isPending: false,
        isError: false,
        total: found.length,
        truncated: rows.length < found.length,
        more: { busy: false, auto: false, onLoad: () => setLoadedCount((n) => n + PAGE) },
      }}
      search={{
        label: 'Search datasets',
        placeholder: 'Search titles and text',
        value: q,
        onChange: setQ,
        server: true,
      }}
      body={{ columns: COLUMNS, rowKey: (d) => d.id, messages: MESSAGES }}
    />
  )
}

export const ServerSearchAndLoadMore: StoryObj<typeof ServerSearchHost> = {
  render: () => <ServerSearchHost />,
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await expect(canvas.getByText(/Loaded 20 of 60/)).toBeVisible()
    await userEvent.click(canvas.getByRole('button', { name: 'Load more' }))
    await expect(await canvas.findByText(/Loaded 40 of 60/)).toBeVisible()
  },
}

const DOMAIN_FACET = DATASET_FACETS[0]!

function ServerFiltersHost() {
  const [selection, setSelection] = useState<FacetSelection>({})
  const [loadedCount, setLoadedCount] = useState(PAGE / 2)
  const domains = selection.domain ?? []
  const found = MANY.filter((d) => domains.length === 0 || domains.includes(d.domain))
  const rows = found.slice(0, loadedCount)
  const counts: Record<string, number> = {}
  for (const d of MANY) counts[d.domain] = (counts[d.domain] ?? 0) + 1
  return (
    <IndexPage<Dataset>
      header={{ title: 'Datasets', count: 'auto' }}
      query={{
        data: rows,
        isPending: false,
        isError: false,
        total: found.length,
        truncated: rows.length < found.length,
        more: { busy: false, auto: false, onLoad: () => setLoadedCount((n) => n + PAGE / 2) },
      }}
      search={{ label: 'Search datasets', value: '', onChange: () => {}, server: true }}
      facets={{
        label: 'Filter datasets',
        list: [{ ...DOMAIN_FACET, counts }],
        selection,
        onChange: setSelection,
        noun: 'dataset',
      }}
      body={{ columns: COLUMNS, rowKey: (d) => d.id, messages: MESSAGES }}
    />
  )
}

export const ServerAppliedFilters: StoryObj<typeof ServerFiltersHost> = {
  render: () => <ServerFiltersHost />,
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await userEvent.click(canvas.getByRole('button', { name: 'Filter' }))
    await userEvent.click(within(document.body).getByRole('checkbox', { name: /^Sales/ }))
    await userEvent.keyboard('{Escape}')
    const sales = MANY.filter((d) => d.domain === 'Sales').length
    await expect(await canvas.findByText(`${sales} datasets`)).toBeVisible()
    await expect(canvas.getByText(new RegExp(`Loaded \\d+ of ${sales}`))).toBeVisible()
  },
}

function ServerRelaxHost() {
  const [q, setQ] = useState('ledger')
  const [selection, setSelection] = useState<FacetSelection>({ domain: ['Sales'] })
  const domains = selection.domain ?? []
  const searched = MANY.filter((d) => matchesAllTerms(searchText(d), q))
  const found = searched.filter((d) => domains.length === 0 || domains.includes(d.domain))
  const counts: Record<string, number> = {}
  for (const d of searched) counts[d.domain] = (counts[d.domain] ?? 0) + 1
  return (
    <IndexPage<Dataset>
      header={{ title: 'Datasets', count: 'auto' }}
      query={{ data: found.slice(0, PAGE), isPending: false, isError: false, total: found.length }}
      search={{ label: 'Search datasets', value: q, onChange: setQ, server: true }}
      facets={{
        label: 'Filter datasets',
        list: [{ ...DOMAIN_FACET, counts, countsCover: true }],
        selection,
        onChange: setSelection,
        noun: 'dataset',
      }}
      body={{ columns: COLUMNS, rowKey: (d) => d.id, messages: MESSAGES }}
    />
  )
}

export const ServerAppliedRelax: StoryObj<typeof ServerRelaxHost> = {
  render: () => <ServerRelaxHost />,
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    const ledgers = MANY.filter((d) => matchesAllTerms(searchText(d), 'ledger')).length
    await userEvent.click(
      await canvas.findByRole('button', { name: new RegExp(`Domain: Sales.*shows ${ledgers}`) }),
    )
    await expect(await canvas.findByText(`${ledgers} datasets`)).toBeVisible()
  },
}

function DrawnSearchHost() {
  const [q, setQ] = useState('')
  const [salesOnly, setSalesOnly] = useState(true)
  const inputRef = useRef<HTMLInputElement | null>(null)
  const rows = DATASETS.filter(
    (d) => (!salesOnly || d.domain === 'Sales') && matchesAllTerms(searchText(d), q),
  )
  return (
    <IndexPage<Dataset>
      header={{ title: 'Datasets', count: 'auto' }}
      tabs={
        <div className="index-toolbar">
          <SearchInput
            ref={inputRef}
            type="search"
            className="index-toolbar__search"
            aria-label="Search datasets"
            aria-keyshortcuts="/"
            autoComplete="off"
            value={q}
            disableDebounce
            allowClear
            onValueChange={setQ}
          />
          <Button
            type="button"
            variant="secondary"
            aria-pressed={salesOnly}
            onClick={() => setSalesOnly(!salesOnly)}
          >
            Sales only
          </Button>
        </div>
      }
      chrome="none"
      query={{ data: rows, isPending: false, isError: false, narrowed: Boolean(q) || salesOnly }}
      search={{
        label: 'Search datasets',
        value: q,
        onChange: setQ,
        onClear: () => {
          setQ('')
          setSalesOnly(false)
        },
        server: true,
        drawn: { inputRef, filtered: salesOnly },
      }}
      body={{
        columns: COLUMNS,
        rowKey: (d) => d.id,
        messages: { ...MESSAGES, nothingFound: 'No dataset matches.' },
      }}
    />
  )
}

export const SearchDrawnByThePage: StoryObj<typeof DrawnSearchHost> = {
  render: () => <DrawnSearchHost />,
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    const box = canvas.getByRole('searchbox', { name: 'Search datasets' })
    await userEvent.keyboard('/')
    await expect(box).toHaveFocus()
    await userEvent.type(box, 'zzz')
    await expect(canvas.getByText('No dataset matches.')).toBeVisible()
    await userEvent.click(canvas.getByRole('button', { name: 'Clear search and filters' }))
    await expect(box).toHaveValue('')
    await expect(canvas.getByRole('button', { name: 'Sales only' })).toHaveAttribute(
      'aria-pressed',
      'false',
    )
  },
}
