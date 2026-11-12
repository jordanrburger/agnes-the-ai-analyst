import { Badge, Button, TextInput } from '@keboola/design'
import type { Meta, StoryObj } from '@storybook/react-vite'
import { useState, type ReactNode } from 'react'
import { fn } from 'storybook/test'
import {
  DetailPage,
  FactList,
  IndexBody,
  PageHeader,
  Note,
  SideNav,
  StateView,
  type Column,
  type DetailSection,
  type QueryLike,
} from '.'
import {
  failed,
  loaded,
  NOT_FOUND,
  PACKAGE_DETAIL,
  PACKAGE_DETAIL_EMPTY,
  pending,
  SERVER_ERROR,
  type PackageDetail,
  type PackageTable,
} from './fixtures/archetypes'

const SIBLINGS = [
  { id: 'overview', label: 'Overview', href: '#' },
  { id: 'tables', label: 'Tables', href: '#' },
  { id: 'access', label: 'Access', href: '#', separated: true },
]

const TABLE_COLUMNS: Column<PackageTable>[] = [
  { id: 'name', header: 'Table', cell: (t) => <code>{t.name}</code> },
  { id: 'mode', header: 'Mode', cell: (t) => t.mode },
  {
    id: 'rows',
    header: 'Rows',
    className: 'num',
    headClassName: 'num',
    cell: (t) => t.rows.toLocaleString('en-US'),
  },
]

function tablesSection(pkg: PackageDetail, onAddTable: () => void): DetailSection {
  return {
    id: 'tables',
    title: 'Tables',
    badges: (
      <Badge variant="pill" color="gray-inverse">
        {pkg.tables.length}
      </Badge>
    ),
    meta: 'Every table a member of a granted group can pull.',
    actions: (
      <Button type="button" size="small" variant="secondary" onClick={onAddTable}>
        Add table
      </Button>
    ),
    body: (
      <IndexBody<PackageTable>
        columns={TABLE_COLUMNS}
        rows={pkg.tables}
        rowKey={(t) => t.name}
        state={pkg.tables.length === 0 ? 'empty' : 'ready'}
        messages={{
          loading: 'Loading tables…',
          empty: 'No tables in this package yet.',
        }}
      />
    ),
    footer: 'Remote tables are queried on the warehouse and never copied to a laptop.',
  }
}

function factSections(pkg: PackageDetail): DetailSection[] {
  return [
    {
      id: 'details',
      title: 'Details',
      body: (
        <FactList
          facts={[
            { label: 'Created', value: pkg.createdAt },
            { label: 'Updated', value: pkg.updatedAt },
          ]}
        />
      ),
    },
    {
      id: 'access',
      title: 'Access',
      body:
        pkg.groups.length > 0 ? (
          <FactList facts={pkg.groups.map((group) => ({ label: group, value: 'Required' }))} />
        ) : (
          <StateView state="empty" message="No group is granted this package." />
        ),
    },
  ]
}

interface PackageDetailPageProps {
  query: QueryLike<PackageDetail>
  factsOnly?: boolean
  withProse?: boolean
  framedAside?: boolean
  inSideNav?: boolean
  rememberSections?: boolean
  onEdit: () => void
  onAddTable: () => void
}

function PackageDetailPage({
  query,
  factsOnly = false,
  withProse = false,
  framedAside = false,
  inSideNav = false,
  rememberSections = false,
  onEdit,
  onAddTable,
}: PackageDetailPageProps) {
  return (
    <DetailPage<PackageDetail>
      rememberSections={rememberSections}
      nav={inSideNav ? <SideNav title="Package" items={SIBLINGS} current="overview" /> : undefined}
      query={query}
      header={(pkg) => ({
        eyebrow: 'Data package',
        title: pkg.name,
        subtitle: pkg.description,
        back: { href: '#', label: 'All data packages' },
        kind: 'data',
        status: pkg.status === 'draft' ? { label: 'Draft', tone: 'draft' } : undefined,
        facts: [
          { label: 'Tables', value: String(pkg.tables.length) },
          { label: 'Owner', value: pkg.owner },
        ],
        secondaryAction: (
          <Button asChild variant="secondary">
            <a href="#">Open analyst page</a>
          </Button>
        ),
        primaryAction: (
          <Button type="button" onClick={onEdit}>
            Edit
          </Button>
        ),
        menu: [
          { label: 'Copy link', onSelect: () => {} },
          { label: 'Delete package', onSelect: () => {}, danger: true },
        ],
      })}
      notes={(pkg) =>
        pkg.status === 'draft' ? (
          <Note tone="warn" action={{ label: 'Publish', href: '#' }}>
            This package is a draft. Members of granted groups do not see it until it is published.
          </Note>
        ) : null
      }
      sections={(pkg) =>
        factsOnly
          ? []
          : [
              ...(withProse
                ? [
                    {
                      id: 'about',
                      title: 'About this package',
                      frame: false,
                      body: (
                        <p>
                          Orders, line items and refunds for the sales team, refreshed nightly. Use
                          it with Finance ledger when you need recognized revenue.
                        </p>
                      ),
                    },
                  ]
                : []),
              rememberSections
                ? { ...tablesSection(pkg, onAddTable), collapsible: 'open' as const }
                : tablesSection(pkg, onAddTable),
              ...(rememberSections
                ? [
                    {
                      id: 'story-remembered-notes',
                      title: 'Notes',
                      collapsible: 'closed' as const,
                      body: <p>Close or open this section, then reload the story.</p>,
                    },
                  ]
                : []),
            ]
      }
      aside={(pkg) =>
        framedAside ? factSections(pkg).map((s) => ({ ...s, frame: true })) : factSections(pkg)
      }
      loading={<StateView state="loading" message="Loading data package…" />}
      failed={
        <StateView
          state="failed"
          message="Could not load this data package."
          action={
            <Button type="button" variant="secondary">
              Retry
            </Button>
          }
        />
      }
      notFound={
        <StateView
          state="not_found"
          message="This data package does not exist or was deleted."
          action={
            <Button asChild variant="secondary">
              <a href="#">Back to data packages</a>
            </Button>
          }
        />
      }
    />
  )
}

const ANATOMY = [
  ['Back link', 'Names where it goes: the parent ("CRM") or the list ("All data packages").'],
  [
    'Identity',
    'Kind tile, eyebrow naming the entity type (required), title, at most one status badge.',
  ],
  [
    'Actions',
    'secondaryAction, then primaryAction, then the ⋯ menu. Ask Agnes is always secondary.',
  ],
  ['Fact band', 'Three to six facts that answer "can I trust it and does it fit".'],
  ['Notes', 'At most two: "watch out" (warn) or "do this next" (neutral).'],
  ['Sections', 'About and fit, contents, how to use it, history, settings, admin last.'],
  ['Context', 'Belongs to, related, owner, Manage. Side column on admin pages only.'],
]

const RULES = [
  [
    'Every page states its type',
    'eyebrow is required on a DetailPage header and names the entity type, never a nav category.',
  ],
  [
    'Back names the destination',
    'The parent entity when there is one, otherwise "All <things>". No "Back to", no ‹.',
  ],
  [
    'Status lives in one place',
    'status renders one badge beside the title; facts never repeat it.',
  ],
  [
    'One primary, chosen by the job and the state',
    'If the primary cannot work right now, replace it with the fix or leave it out and say why in a note.',
  ],
  ['Two visible actions, then ⋯', 'secondaryAction, primaryAction, menu. Nothing else.'],
  [
    'Danger lives in ⋯ or on its row',
    'Destructive menu items take danger: true and sit last. Never in the header bar, side column or a section header. Never wider than the entity, never against yourself.',
  ],
  [
    'A fact appears once',
    'Key facts in the band, reference facts in the context area, warnings in one note.',
  ],
  [
    'Notes are for "watch out" and "do this next"',
    'At most two, each with at most one text-link action.',
  ],
  ['Sections follow the decision', 'Titles are nouns for the content. "Actions" is not a section.'],
  [
    'Same concept, same word',
    'Updated, Download locally, query mode values as-is, on analyst and admin views alike.',
  ],
  ['Long lists stay usable', 'Search past 10 items, "Show all" past 25, count beside the title.'],
  [
    'Empty and broken states are designed',
    'Empty: what is missing, why, who can fix it. Not found and failed replace the whole page.',
  ],
  [
    'Phone keeps the order',
    'Identity, subtitle, actions, facts, notes, sections, context. Nothing clips.',
  ],
]

const GRAMMAR = [
  ['Grey band', 'Key facts. One per page.'],
  ['Amber note', 'Caution. Keeps its border.'],
  ['Bordered card', 'Data: a table or list of child records. Nothing else.'],
  ['Grey block', 'Code, SQL, commands.'],
  ['Open', 'Prose, lists, settings, timelines, related links, empty states.'],
]

const TYPE = [
  ['Title', '28/36 semibold, −0.01em; 22/28 on phones.'],
  ['Eyebrow', '12/16 medium, muted, sentence case.'],
  ['Subtitle', '15/22, secondary ink, at most 68 characters wide.'],
  ['Section heading', '18/26 semibold, no icon, no uppercase group label above it.'],
  ['Table header row', 'White, 12/16 medium, muted, sentence case, hairline below.'],
  ['Header frame', 'No border, card or hairline; 32px to the first block below.'],
]

function Block({ id, title, children }: { id: string; title: string; children: ReactNode }) {
  return (
    <section className="detail-page__open" aria-labelledby={`${id}-title`}>
      <div className="detail-page__open-head">
        <h3 id={`${id}-title`} className="detail-page__open-title">
          {title}
        </h3>
      </div>
      <div className="detail-page__open-body">{children}</div>
    </section>
  )
}

function List({ items, ordered }: { items: string[][]; ordered?: boolean }) {
  const rows = items.map(([name, text]) => (
    <li key={name}>
      <b>{name}.</b> {text}
    </li>
  ))
  return ordered ? <ol>{rows}</ol> : <ul>{rows}</ul>
}

function DetailPageRules() {
  return (
    <div className="detail-page" data-variant="showcase" style={{ maxWidth: 960 }}>
      <PageHeader
        back={{ href: '#', label: 'All data packages' }}
        eyebrow="Data package"
        title="CRM"
        kind="data"
        status={{
          label: 'Not downloaded',
          tone: 'draft',
          hint: 'Download it to query it on your laptop.',
        }}
        subtitle="Accounts, contacts, pipeline and signed orders from the company CRM, refreshed nightly."
        secondaryAction={<Button variant="secondary">Ask Agnes</Button>}
        primaryAction={<Button>Download locally</Button>}
        menu={[
          { label: 'Manage in Admin', href: '#manage' },
          { label: 'Delete package', onSelect: () => {}, danger: true },
        ]}
        facts={[
          { label: 'Tables', value: '6' },
          { label: 'Size', value: '167.8 MB' },
          { label: 'Updated', value: 'Today', hint: 'Oct 9, 2026' },
          { label: 'Owner', value: 'Jane Doe' },
        ]}
      />
      <div className="detail-page__main">
        <Block id="anatomy" title="Anatomy, in order">
          <List items={ANATOMY} ordered />
        </Block>
        <Block id="rules" title="Rules">
          <List items={RULES} ordered />
        </Block>
        <Block id="grammar" title="Visual grammar">
          <List items={GRAMMAR} />
        </Block>
        <Block id="type" title="Type and frame">
          <List items={TYPE} />
        </Block>
      </div>
    </div>
  )
}

const meta = {
  title: 'Archetypes/DetailPage',
  component: PackageDetailPage,
  parameters: { chrome: 'admin' },
  args: {
    query: loaded(PACKAGE_DETAIL),
    onEdit: fn(),
    onAddTable: fn(),
  },
} satisfies Meta<typeof PackageDetailPage>

export default meta
type Story = StoryObj<typeof meta>

export const Populated: Story = {}

export const DraftWithNoteAndEmptySections: Story = {
  args: { query: loaded(PACKAGE_DETAIL_EMPTY) },
}

export const OpenProseSection: Story = {
  args: { withProse: true },
}

export const FramedAside: Story = {
  args: { framedAside: true },
}

export const SingleColumn: Story = {
  args: { factsOnly: true },
}

export const InSideNav: Story = {
  args: { inSideNav: true },
}

export const RememberedSections: Story = {
  args: { rememberSections: true },
}

export const Loading: Story = {
  args: { query: pending() },
}

export const NotFound: Story = {
  args: { query: failed(NOT_FOUND) },
}

export const Failed: Story = {
  args: { query: failed(SERVER_ERROR) },
}

export const Rules: Story = {
  render: () => <DetailPageRules />,
  parameters: { sheet: true, chrome: undefined },
}

function ControlledDetailExample() {
  const [open, setOpen] = useState(false)
  return (
    <DetailPage
      query={loaded(PACKAGE_DETAIL)}
      header={(pkg) => ({ title: pkg.name })}
      sectionsBar
      sections={() => [
        {
          id: 'controlled-settings',
          title: 'Settings',
          collapsible: 'closed',
          open,
          onOpenChange: setOpen,
          body: <p>Opening a linked setting can reveal this section without losing its draft.</p>,
        },
        {
          id: 'controlled-history',
          title: 'History',
          collapsible: 'closed',
          body: <p>Expand all and Collapse all also control the settings section.</p>,
        },
      ]}
      loading={<p>Loading</p>}
      notFound={<p>Not found</p>}
    />
  )
}

export const ControlledSections: Story = { render: () => <ControlledDetailExample /> }

function RetainedSectionsExample() {
  const [settings, setSettings] = useState(false)
  return (
    <DetailPage
      query={loaded(PACKAGE_DETAIL)}
      header={(pkg) => ({ title: pkg.name })}
      notes={() => (
        <Button variant="secondary" onClick={() => setSettings((current) => !current)}>
          {settings ? 'Show overview' : 'Show settings'}
        </Button>
      )}
      sectionsBar
      sections={() => [
        {
          id: 'retained-overview',
          title: 'Overview',
          hidden: settings,
          body: <p>Switch views and return to the unfinished settings.</p>,
        },
        {
          id: 'retained-settings',
          title: 'Settings',
          hidden: !settings,
          collapsible: 'open',
          body: <TextInput aria-label="Unpublished title" defaultValue="Working copy" />,
        },
      ]}
      loading="Loading"
      notFound="Not found"
    />
  )
}

export const RetainedSections: Story = { render: () => <RetainedSectionsExample /> }
