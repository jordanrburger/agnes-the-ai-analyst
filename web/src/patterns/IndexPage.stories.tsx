import { Button } from '@keboola/design'
import type { Meta, StoryObj } from '@storybook/react-vite'
import { useState } from 'react'
import { expect, fn, userEvent, within } from 'storybook/test'
import {
  ConfirmAction,
  FactList,
  IndexPage,
  IndexSection,
  PrimaryActionButton,
  RowActions,
  SidePanel,
  StatusMark,
  type Column,
  type QueryLike,
} from '.'
import {
  failed,
  loaded,
  PACKAGES,
  pending,
  SERVER_ERROR,
  type PackageRow,
  type PackageStatus,
} from './fixtures/archetypes'
import { sentenceWord } from './statusWords'

const STATUS_TONE = {
  active: 'ready',
  draft: 'draft',
  archived: 'stopped',
} as const

function StatusBadge({ status }: { status: PackageStatus }) {
  return <StatusMark tone={STATUS_TONE[status]} label={sentenceWord(status)} />
}

const COLUMNS: Column<PackageRow>[] = [
  {
    id: 'name',
    header: 'Name',
    cell: (row) => (
      <a className="index-page__name" href="#">
        {row.name}
      </a>
    ),
  },
  { id: 'owner', header: 'Owner', cell: (row) => row.owner },
  { id: 'tables', header: 'Tables', className: 'num', headClassName: 'num', cell: (r) => r.tables },
  { id: 'status', header: 'Status', cell: (row) => <StatusBadge status={row.status} /> },
  { id: 'updated', header: 'Updated', cell: (row) => row.updatedAt },
]

const MESSAGES = {
  loading: 'Loading data packages…',
  empty: 'No data packages yet. Create one to grant several tables to a group at once.',
  nothingFound: 'No data package matches this search.',
  failed: 'Could not load data packages. Try again in a moment.',
}

function searchText(row: PackageRow) {
  return [row.name, row.owner]
}

function PackageCard(row: PackageRow) {
  return (
    <>
      <strong>{row.name}</strong>
      <p>{row.description}</p>
      <StatusBadge status={row.status} />
    </>
  )
}

interface PackagesIndexProps {
  query: QueryLike<PackageRow[]>
  initialSearch?: string
  cards?: boolean
  onCreate: () => void
  onDelete: (row: PackageRow) => void
}

function PackagesIndex({
  query,
  initialSearch = '',
  cards = false,
  onCreate,
  onDelete,
}: PackagesIndexProps) {
  const [term, setTerm] = useState(initialSearch)
  const [viewing, setViewing] = useState<PackageRow | null>(null)
  const [deleting, setDeleting] = useState<PackageRow | null>(null)
  return (
    <IndexPage<PackageRow>
      header={{
        eyebrow: 'Admin',
        title: 'Data packages',
        subtitle: 'Bundles of tables granted to groups as one unit.',
      }}
      query={query}
      search={{
        label: 'Search data packages',
        placeholder: 'Search by name or owner',
        value: term,
        onChange: setTerm,
        searchText,
      }}
      primaryAction={{ label: 'New package', onClick: onCreate }}
      cards={cards ? { card: PackageCard, defaultView: 'cards' } : undefined}
      body={{
        columns: COLUMNS,
        rowKey: (row) => row.id,
        messages: MESSAGES,
        rowActions: (row) => (
          <RowActions
            actions={[
              { label: 'View', ariaLabel: `View ${row.name}`, onClick: () => setViewing(row) },
              {
                label: 'Delete',
                ariaLabel: `Delete ${row.name}`,
                tone: 'danger',
                onClick: () => setDeleting(row),
              },
            ]}
          />
        ),
      }}
    >
      <SidePanel
        open={viewing !== null}
        onOpenChange={(open) => {
          if (!open) setViewing(null)
        }}
        title={viewing?.name ?? ''}
        subtitle={viewing?.description}
        footer={
          <Button type="button" variant="secondary" onClick={() => setViewing(null)}>
            Close
          </Button>
        }
      >
        {viewing && (
          <FactList
            facts={[
              { label: 'Owner', value: viewing.owner },
              { label: 'Tables', value: viewing.tables },
              { label: 'Status', value: <StatusBadge status={viewing.status} /> },
              { label: 'Updated', value: viewing.updatedAt },
            ]}
          />
        )}
      </SidePanel>
      <ConfirmAction
        open={deleting !== null}
        title={deleting ? `Delete ${deleting.name}?` : ''}
        body="Groups granted this package lose access to its tables. The tables themselves stay registered."
        confirmLabel="Delete"
        busy={false}
        onCancel={() => setDeleting(null)}
        onConfirm={() => {
          if (deleting) onDelete(deleting)
          setDeleting(null)
        }}
      />
    </IndexPage>
  )
}

const meta = {
  title: 'Archetypes/IndexPage',
  component: PackagesIndex,
  parameters: { chrome: 'admin' },
  args: {
    query: loaded(PACKAGES),
    onCreate: fn(),
    onDelete: fn(),
  },
} satisfies Meta<typeof PackagesIndex>

export default meta
type Story = StoryObj<typeof meta>

export const Populated: Story = {}

export const Loading: Story = {
  args: { query: pending() },
}

export const Empty: Story = {
  args: { query: loaded([]) },
}

export const Failed: Story = {
  args: { query: failed(SERVER_ERROR) },
}

export const NothingFound: Story = {
  args: { initialSearch: 'payroll' },
}

export const CardsView: Story = {
  args: { cards: true },
}

export const SidePanelOpen: Story = {
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await userEvent.click(canvas.getByRole('button', { name: 'View Sales orders' }))
    const page = within(canvasElement.ownerDocument.body)
    await expect(await page.findByRole('dialog', { name: 'Sales orders' })).toBeVisible()
  },
}

export const ConfirmDeleteOpen: Story = {
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await userEvent.click(canvas.getByRole('button', { name: 'Delete Finance' }))
    await within(document.body).findByRole('dialog', { name: 'Delete Finance?' })
  },
}

const ACTIVE = PACKAGES.filter((row) => row.status !== 'archived')
const ARCHIVED = PACKAGES.filter((row) => row.status === 'archived')

function PackageSection({ title, rows }: { title: string; rows: PackageRow[] }) {
  return (
    <IndexSection<PackageRow>
      title={title}
      meta={`${rows.length} packages`}
      query={loaded(rows)}
      empty={<p>Nothing here yet.</p>}
      body={{ columns: COLUMNS, rowKey: (row) => row.id, messages: MESSAGES }}
    />
  )
}

export const Sections: Story = {
  render: () => (
    <IndexPage
      header={{ eyebrow: 'Admin', title: 'Data packages' }}
      sections={
        <>
          <PackageSection title="In use" rows={ACTIVE} />
          <PackageSection title="Archived" rows={ARCHIVED} />
        </>
      }
    />
  ),
}

export const Beside: Story = {
  render: () => (
    <IndexPage
      header={{ eyebrow: 'Admin', title: 'Data packages' }}
      beside={
        <aside aria-label="Legend">
          <p>
            A legend for what the list draws sits here on wide screens and under it on narrow ones.
          </p>
        </aside>
      }
      sections={<PackageSection title="In use" rows={ACTIVE} />}
    />
  ),
}

export const HeaderActions: Story = {
  render: () => (
    <IndexPage
      header={{ eyebrow: 'Admin', title: 'Data packages', count: PACKAGES.length }}
      secondaryAction={{ label: 'Suggest packages by bucket', href: '#' }}
      primaryAction={{
        label: 'New',
        menu: [
          { label: 'New package', href: '#' },
          { label: 'New memory domain', href: '#' },
        ],
      }}
      sections={<PackageSection title="In use" rows={ACTIVE} />}
    />
  ),
}

export const NewMenuOnItsOwn: Story = {
  render: () => (
    <PrimaryActionButton
      action={{
        label: 'New',
        menu: [
          { label: 'New artifact', onClick: () => undefined },
          { label: 'New report', href: '#' },
        ],
      }}
    />
  ),
}
