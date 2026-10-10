import { Badge } from '@keboola/design'
import { Archive } from '@keboola/design/icons'
import type { Meta, StoryObj } from '@storybook/react-vite'
import { useState, type ReactNode } from 'react'
import {
  DisplayMenu,
  IndexPage,
  flatList,
  IndexSection,
  sharedSection,
  ViewTabs,
  type Column,
  type Facet,
  type FacetSelection,
} from '.'
import { loaded, PACKAGES, type PackageRow, type PackageStatus } from './fixtures/archetypes'

const COLUMNS: Column<PackageRow>[] = [
  { id: 'name', header: 'Name', cell: (row) => row.name },
  { id: 'owner', header: 'Owner', cell: (row) => row.owner },
  {
    id: 'status',
    header: 'Status',
    cell: (row) => (
      <Badge variant="pill" color="gray-inverse">
        {row.status}
      </Badge>
    ),
  },
]

const MESSAGES = {
  loading: 'Loading data packages…',
  empty: 'No data packages yet.',
  nothingFound: 'No data package matches.',
  failed: 'Could not load data packages.',
}

const FACETS = [
  { key: 'owner', label: 'Owner', values: (r: PackageRow) => [r.owner] },
  { key: 'status', label: 'Status', values: (r: PackageRow) => [r.status] },
]

type ViewId = 'all' | PackageStatus

const VIEWS: { id: ViewId; label: string }[] = [
  { id: 'all', label: 'All' },
  { id: 'active', label: 'Active' },
  { id: 'draft', label: 'Drafts' },
]

function ListToolbarExample() {
  const [view, setView] = useState<ViewId>('all')
  const [term, setTerm] = useState('')
  const [selection, setSelection] = useState<FacetSelection>({})
  const [ordering, setOrdering] = useState('name')
  const [layout, setLayout] = useState<'list' | 'grid'>('list')
  const inView = PACKAGES.filter((p) => view === 'all' || p.status === view)
  const sorted = [...inView].sort((a, b) =>
    ordering === 'owner' ? a.owner.localeCompare(b.owner) : a.name.localeCompare(b.name),
  )
  return (
    <IndexPage<PackageRow>
      header={{ eyebrow: 'Admin', title: 'Data packages' }}
      primaryAction={{ label: 'New package', onClick: () => undefined }}
      views={
        <ViewTabs
          views={VIEWS.map((v) => ({
            ...v,
            href: `#${v.id}`,
            count: PACKAGES.filter((p) => v.id === 'all' || p.status === v.id).length,
          }))}
          activeId={view}
          places={[
            {
              id: 'archived',
              label: 'Archived',
              icon: <Archive aria-hidden size={14} />,
              href: '#archived',
            },
          ]}
          onSelect={(id) => setView(id as ViewId)}
        />
      }
      query={loaded(sorted)}
      search={{
        label: 'Search data packages',
        placeholder: 'Search by name or owner',
        value: term,
        onChange: setTerm,
        matches: (r, t) => `${r.name} ${r.owner}`.toLowerCase().includes(t.trim().toLowerCase()),
      }}
      facets={{
        label: 'Filter data packages',
        list: FACETS,
        selection,
        onChange: setSelection,
        noun: 'data package',
      }}
      display={
        <DisplayMenu
          layout={{ value: layout, onChange: setLayout }}
          ordering={{
            items: [
              { value: 'name', label: 'Name' },
              { value: 'owner', label: 'Owner' },
            ],
            value: ordering,
            onChange: setOrdering,
          }}
          changed={ordering !== 'name' || layout !== 'list'}
          onReset={() => {
            setOrdering('name')
            setLayout('list')
          }}
        />
      }
      cards={{
        card: (r) => <strong>{r.name}</strong>,
        view: layout === 'grid' ? 'cards' : 'table',
        onViewChange: (v) => setLayout(v === 'cards' ? 'grid' : 'list'),
      }}
      body={{ columns: COLUMNS, rowKey: (r) => r.id, messages: MESSAGES }}
    />
  )
}

interface Domain {
  id: string
  name: string
  owner: string
}

const DOMAINS: Domain[] = [
  { id: 'd1', name: 'Customer onboarding', owner: 'jane.doe@example.com' },
  { id: 'd2', name: 'Pricing decisions', owner: 'john.roe@example.com' },
]

const DOMAIN_COLUMNS: Column<Domain>[] = [
  { id: 'name', header: 'Name', cell: (row) => row.name },
  { id: 'owner', header: 'Owner', cell: (row) => row.owner },
]

const DOMAIN_FACETS: Facet<Domain>[] = [{ key: 'owner', label: 'Owner', values: (d) => [d.owner] }]

interface Entry {
  id: string
  name: string
  kind: string
  owner: string
}

const ENTRY_COLUMNS: Column<Entry>[] = [
  { id: 'name', header: 'Name', cell: (e) => e.name },
  { id: 'kind', header: 'Kind', cell: (e) => e.kind },
  { id: 'owner', header: 'Owner', cell: (e) => e.owner },
]

const toEntry =
  (kind: string) =>
  (r: { id: string; name: string; owner: string }): Entry => ({ ...r, kind })

function MultiSectionExample({ initialGrouping = 'kind' }: { initialGrouping?: string }) {
  const [grouping, setGrouping] = useState(initialGrouping)
  const [ordering, setOrdering] = useState('name')
  const [term, setTerm] = useState('')
  const [selection, setSelection] = useState<FacetSelection>({})
  return (
    <IndexPage
      header={{ eyebrow: 'Admin', title: 'Data' }}
      primaryAction={{
        label: 'New',
        menu: [
          { label: 'New package', href: '#new-package' },
          { label: 'New memory domain', href: '#new-domain' },
        ],
      }}
      secondaryAction={{ label: 'Suggest packages by bucket', href: '#suggest' }}
      sharedToolbar={{
        search: {
          label: 'Search packages and memory domains',
          placeholder: 'Search packages and memory domains…',
          value: term,
          onChange: setTerm,
        },
        facets: { label: 'Filter packages and memory domains', selection, onChange: setSelection },
        flat: flatList<Entry>({
          columns: ENTRY_COLUMNS,
          rowKey: (e) => `${e.kind}:${e.id}`,
          groupings: [{ id: 'owner', label: 'Owner', groupOf: (e) => e.owner }],
          orderings: [
            { id: 'name', label: 'Name', compare: (a, b) => a.name.localeCompare(b.name) },
            { id: 'owner', label: 'Owner', compare: (a, b) => a.owner.localeCompare(b.owner) },
          ],
          messages: {
            loading: 'Loading…',
            empty: 'Nothing yet.',
            nothingFound: 'Nothing matches.',
          },
          grouping,
          onGroupingChange: setGrouping,
          ordering,
          onOrderingChange: setOrdering,
        }),
        sections: [
          sharedSection({
            id: 'packages',
            name: 'Packages',
            noun: 'package',
            rows: PACKAGES,
            toFlat: toEntry('Data package'),
            facets: FACETS,
            matches: (r, t) => `${r.name} ${r.owner}`.toLowerCase().includes(t.toLowerCase()),
          }),
          sharedSection({
            id: 'domains',
            name: 'Memory domains',
            noun: 'domain',
            rows: DOMAINS,
            toFlat: toEntry('Memory domain'),
            facets: DOMAIN_FACETS,
            matches: (r, t) => `${r.name} ${r.owner}`.toLowerCase().includes(t.toLowerCase()),
          }),
        ],
      }}
      sections={
        <>
          <IndexSection
            sectionId="packages"
            title="Data Packages"
            query={loaded(PACKAGES)}
            nothingFound={<div className="adp-noresults">No packages match these filters.</div>}
            body={{ columns: COLUMNS, rowKey: (r) => r.id, messages: MESSAGES }}
          />
          <IndexSection
            sectionId="domains"
            title="Memory Domains"
            query={loaded(DOMAINS)}
            nothingFound={<div className="adp-noresults">No memory domains match.</div>}
            body={{ columns: DOMAIN_COLUMNS, rowKey: (r) => r.id, messages: MESSAGES }}
          />
        </>
      }
    />
  )
}

const RULES = [
  [
    'One control per job',
    'Views pick the set, Filter narrows it, Display arranges it, the header acts.',
  ],
  ['Views change which records show', 'Display never does.'],
  [
    'Every filter lives in a view tab or the Filter menu',
    'No segmented controls, standalone Selects or stat cards as filters.',
  ],
  ['Stat cards become view tabs', 'With the count on the tab.'],
  [
    'Show only what the list needs',
    'Views with 2+ views, Filter with 1+ optional filter, Display with at least one choice. A short list may have only search.',
  ],
  [
    'Changed views are marked',
    'Changing a view’s filters puts a dot on its tab. Saving your own views is for big, busy lists only.',
  ],
  [
    'Views left, places right',
    'Views on the left of the tab row; other places (sibling collections, Trash) on the right after a divider, each with an icon.',
  ],
  [
    'Applied filters show as chips',
    'Under the toolbar, with Clear all and an "N of M <things>" count.',
  ],
  [
    'Sort is Ordering inside Display',
    'No sort Select in the toolbar, no clickable column headers.',
  ],
  ['The list state lives in the URL', 'View, search, filters and ordering.'],
  [
    'The primary action is in the page header',
    'Top right, like a detail page. Never in the toolbar.',
  ],
  [
    'One header rule on every page: one secondary, the primary, then ⋯',
    'At most two visible buttons: one secondary action, then the primary, then the ⋯ menu for the rest. A page that creates more than one kind of thing shows one New button with a menu of the options. The same rule holds on detail pages. The free-form header actions slot is frozen by header-actions-guard.test.ts.',
  ],
  [
    'Toolbar order',
    'Search, Filter, Display, grouped on the left. On a phone search fills the row and Filter and Display are icon buttons beside it.',
  ],
  [
    'Groups look the same whatever the grouping',
    'A row with a chevron, the name and the count, foldable. Under Kind each kind is such a row with its own column headers underneath.',
  ],
  [
    'Several kinds on one page are groups',
    'Grouping by kind is the default and shows one section per kind, each with its own columns, count and empty message. Display can regroup (a page-defined grouping, or None) into one table of the columns the kinds share, ordered within each group. Grouping and ordering live in the URL.',
  ],
  [
    'Several sections, one toolbar',
    'Search and Filter cover every section. A filter narrows only the sections that have its field, and its chip names them. Each section keeps its own count and its own empty message. A page with one section keeps that section’s own toolbar.',
  ],
  [
    'Phone',
    'Views become a dropdown; search fills the row with the Filter and Display icon buttons beside it.',
  ],
]

const JOBS = [
  [
    'Views',
    'Which set of records. A tab row above the toolbar; each tab is a named filter preset.',
  ],
  ['Find', 'Search box first, then one Filter menu, then the applied chips under the toolbar.'],
  [
    'Display',
    'How results look: layout, ordering, grouping, fields shown. One menu, right after Filter.',
  ],
  [
    'Act',
    'In the page header: at most one secondary action, the primary (one New menu when there are several things to create), then ⋯.',
  ],
]

function List({ items }: { items: string[][] }) {
  return (
    <ol>
      {items.map(([name, text]) => (
        <li key={name}>
          <b>{name}.</b> {text}
        </li>
      ))}
    </ol>
  )
}

function Block({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="detail-page__open">
      <div className="detail-page__open-head">
        <h3 className="detail-page__open-title">{title}</h3>
      </div>
      <div className="detail-page__open-body">{children}</div>
    </section>
  )
}

function ListToolbarRules() {
  return (
    <div className="detail-page" data-variant="showcase" style={{ maxWidth: 960 }}>
      <div className="detail-page__main">
        <Block title="The four jobs, in order">
          <List items={JOBS} />
        </Block>
        <Block title="Rules">
          <List items={RULES} />
        </Block>
        <Block title="Compose it">
          <p>
            A single list: <code>IndexPage</code> takes <code>views</code> (a <code>ViewTabs</code>
            ), <code>search</code>, <code>facets</code> (the Filter menu, chips and count) and{' '}
            <code>display</code> (a <code>DisplayMenu</code>).
          </p>
          <p>
            Several kinds of record: <code>IndexPage</code> takes <code>sharedToolbar</code> (
            <code>search</code>, <code>facets</code>, a <code>sharedSection</code> per kind and an
            optional <code>flatList</code> for Display grouping) plus one <code>IndexSection</code>{' '}
            per kind with a matching <code>sectionId</code>. See the Several sections story.
          </p>
          <p>
            The header: <code>header</code> (<code>title</code>, <code>count</code>,{' '}
            <code>help</code>, <code>subtitle</code>), at most one <code>secondaryAction</code>,
            then <code>primaryAction</code> (with <code>menu</code> for several things to create).
          </p>
          <p>
            Frozen, never in new code: the <code>filter</code> slot,{' '}
            <code>ExclusiveFacetFilter</code> and the free-form header <code>actions</code> slot.
          </p>
        </Block>
      </div>
    </div>
  )
}

const meta = {
  title: 'Patterns/ListToolbar',
  component: ListToolbarExample,
  parameters: { chrome: 'admin' },
} satisfies Meta<typeof ListToolbarExample>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = {}

export const SeveralSections: Story = {
  render: () => <MultiSectionExample />,
}

export const GroupedByOwner: Story = {
  render: () => <MultiSectionExample initialGrouping="owner" />,
}

export const NoGrouping: Story = {
  render: () => <MultiSectionExample initialGrouping="none" />,
}

export const Rules: Story = {
  render: () => <ListToolbarRules />,
  parameters: { sheet: true, chrome: undefined },
}
