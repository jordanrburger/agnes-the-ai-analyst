import { Badge, Button } from '@keboola/design'
import type { Meta, StoryObj } from '@storybook/react-vite'
import { fn } from 'storybook/test'
import {
  DetailPage,
  FactList,
  IndexBody,
  Note,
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
      <Button type="button" size="small" variant="outline" onClick={onAddTable}>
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
            { label: 'Owner', value: pkg.owner },
            {
              label: 'Status',
              value: pkg.status,
              tone: pkg.status === 'draft' ? 'warn' : undefined,
            },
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
  onEdit: () => void
  onAddTable: () => void
}

function PackageDetailPage({
  query,
  factsOnly = false,
  onEdit,
  onAddTable,
}: PackageDetailPageProps) {
  return (
    <DetailPage<PackageDetail>
      query={query}
      header={(pkg) => ({
        eyebrow: 'Data package',
        title: pkg.name,
        subtitle: pkg.description,
        back: { href: '#', label: 'All data packages' },
        actions: (
          <Button type="button" onClick={onEdit}>
            Edit
          </Button>
        ),
      })}
      notes={(pkg) =>
        pkg.status === 'draft' ? (
          <Note tone="warn" action={{ label: 'Publish', href: '#', variant: 'primary' }}>
            This package is a draft. Members of granted groups do not see it until it is published.
          </Note>
        ) : null
      }
      sections={(pkg) => (factsOnly ? [] : [tablesSection(pkg, onAddTable)])}
      aside={factSections}
      loading={<StateView state="loading" message="Loading data package…" />}
      failed={
        <StateView
          state="failed"
          message="Could not load this data package."
          action={
            <Button type="button" variant="outline">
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
            <Button asChild variant="outline">
              <a href="#">Back to data packages</a>
            </Button>
          }
        />
      }
    />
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

export const SingleColumn: Story = {
  args: { factsOnly: true },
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
