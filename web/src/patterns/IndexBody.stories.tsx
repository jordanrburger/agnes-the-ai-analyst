import { Badge, Button } from '@keboola/design'
import { Pin } from '@keboola/design/icons'
import type { Meta, StoryObj } from '@storybook/react-vite'
import { fn } from 'storybook/test'
import {
  IndexBody,
  IndexResults,
  QuietActions,
  selectColumn,
  type CardContext,
  type Column,
} from './IndexBody'
import { ResourceName } from './ResourceName'
import { DATASETS, formatRows, type Dataset } from './fixtures/catalog'

const MODE_COLOR = { local: 'green', remote: 'blue', materialized: 'purple' } as const

const DATASET_COLUMNS: Column<Dataset>[] = [
  {
    id: 'name',
    header: 'Name',
    cell: (d) => <a href={`#${d.id}`}>{d.name}</a>,
  },
  { id: 'owner', header: 'Owner', cell: (d) => d.owner },
  {
    id: 'mode',
    header: 'Query mode',
    cell: (d) => <Badge color={MODE_COLOR[d.mode]}>{d.mode}</Badge>,
  },
  { id: 'rows', header: 'Rows', cell: (d) => formatRows(d.rows), className: 'num' },
  { id: 'updated', header: 'Updated', cell: (d) => d.updated },
]

function DatasetCard(d: Dataset) {
  return (
    <>
      <strong data-card-title="">{d.name}</strong>
      <div>{d.owner}</div>
      <div>
        <Badge color={MODE_COLOR[d.mode]}>{d.mode}</Badge> {formatRows(d.rows)} rows
      </div>
    </>
  )
}

const meta = {
  title: 'Patterns/IndexBody',
  component: IndexBody<Dataset>,
  args: {
    columns: DATASET_COLUMNS,
    rows: DATASETS,
    rowKey: (d) => d.id,
    state: 'ready',
    messages: {
      loading: 'Loading datasets…',
      empty: 'No datasets registered yet.',
      nothingFound: 'No datasets match these filters.',
      failed: 'Could not load datasets. Try again in a moment.',
      blocked: 'You do not have access to these datasets.',
    },
  },
} satisfies Meta<typeof IndexBody<Dataset>>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = {}

export const WithRowActions: Story = {
  args: {
    rowActions: (d) => (
      <Button variant="secondary" size="small" onClick={fn()}>
        Open {d.name}
      </Button>
    ),
    pinnedActions: true,
  },
}

export const QuietRowActions: Story = {
  args: {
    rowActions: {
      label: (d) => `Actions for ${d.name}`,
      quick: (d) => (
        <Button variant="invisible" size="small" aria-label={`Preview ${d.name}`}>
          Preview
        </Button>
      ),
      menu: (d) => [
        { label: 'Details', onSelect: fn() },
        { label: 'Copy link', onSelect: fn() },
        { label: `Delete ${d.name}`, onSelect: fn(), danger: true },
      ],
    },
  },
}

export const SharedQuietActions: Story = {
  render: () => (
    <>
      {DATASETS.slice(0, 1).map((dataset) => (
        <QuietActions
          key={dataset.id}
          row={dataset}
          view="table"
          spec={{
            label: (row) => `Actions for ${row.name}`,
            quick: (row) => (
              <Button variant="invisible" size="small" aria-label={`Preview ${row.name}`}>
                Preview
              </Button>
            ),
            menu: (row) => [
              { label: `Manage ${row.name}`, onSelect: fn() },
              { label: `Remove ${row.name}`, onSelect: fn(), danger: true },
            ],
          }}
        />
      ))}
    </>
  ),
}

export const QuietRowActionsInCards: Story = {
  args: {
    view: 'cards',
    card: DatasetCard,
    rowActions: {
      label: (d) => `Actions for ${d.name}`,
      menu: () => [{ label: 'Details', onSelect: fn() }],
    },
  },
}

export const QuietRowActionsBesideTheCardTitle: Story = {
  args: {
    view: 'cards',
    card: (d: Dataset, { actions }: CardContext) => (
      <ResourceName
        variant="card"
        kind="data"
        title={d.name}
        meta={`Owned by ${d.owner}`}
        detail={`${d.mode} · ${formatRows(d.rows)} rows`}
        actions={actions}
      />
    ),
    rowActions: {
      label: (d) => `Actions for ${d.name}`,
      quick: (_d, view) =>
        view === 'cards' ? (
          <Button variant="invisible" size="icon-xs" aria-label="Pin">
            <Pin aria-hidden size={16} />
          </Button>
        ) : null,
      menu: () => [{ label: 'Details', onSelect: fn() }],
    },
  },
}

export const GroupWithHint: Story = {
  args: {
    rows: undefined,
    groups: [
      {
        key: 'g',
        label: 'Data packages',
        hint: 'Governed data you can query',
        end: <a href="#">Manage →</a>,
        rows: DATASETS.slice(0, 3),
      },
    ],
  },
}

export const CompactHidesColumns: Story = {
  args: {
    compact: true,
    columns: DATASET_COLUMNS.map((c) =>
      c.id === 'owner' || c.id === 'updated' ? { ...c, compact: 'hide' as const } : c,
    ),
  },
}

export const RowActivate: Story = {
  args: { onRowActivate: fn() },
}

export const Cards: Story = {
  args: {
    view: 'cards',
    card: DatasetCard,
    rowActions: () => (
      <Button variant="secondary" size="small">
        Open
      </Button>
    ),
  },
}

export const ClickableCards: Story = {
  parameters: { sheet: true },
  args: {
    view: 'cards',
    card: DatasetCard,
    onRowActivate: fn(),
    selectedKey: DATASETS[1]?.id,
  },
}

export const WithFooter: Story = {
  args: {
    rows: DATASETS.slice(0, 3),
    footer: <p className="muted">Showing 3 of 8 datasets.</p>,
  },
}

export const CustomResultsLoading: Story = {
  render: () => (
    <IndexResults<Dataset>
      rows={undefined as unknown as Dataset[]}
      state="loading"
      messages={{ loading: 'Loading…', empty: 'No datasets.' }}
      results={() => null}
    />
  ),
}

export const Loading: Story = {
  args: { rows: undefined, state: 'loading' },
}

export const Empty: Story = {
  args: { rows: [], state: 'empty' },
}

export const NothingFound: Story = {
  args: { rows: [], state: 'nothing_found' },
}

export const Failed: Story = {
  args: { rows: undefined, state: 'failed' },
}

export const Blocked: Story = {
  args: { rows: undefined, state: 'blocked' },
}

export const CustomResults: Story = {
  render: (args) => (
    <IndexResults<Dataset>
      messages={args.messages}
      rows={DATASETS.slice(0, 3)}
      state="ready"
      results={(rows) => (
        <ul>
          {rows.map((d) => (
            <li key={d.id}>{d.name}</li>
          ))}
        </ul>
      )}
    />
  ),
}

const TIER_OPTIONS = [
  { value: 'available', label: 'Optional' },
  { value: 'required', label: 'Automatic' },
] as const

export const ImmediateSaveSelect: Story = {
  args: {
    columns: [
      ...DATASET_COLUMNS.slice(0, 1),
      selectColumn<Dataset, 'available' | 'required'>({
        id: 'tier',
        header: 'Tier',
        options: TIER_OPTIONS,
        value: (d) => (d.id.length % 2 ? 'required' : 'available'),
        label: (d) => `Tier for ${d.id}`,
        onSave: (d) =>
          new Promise((resolve, reject) =>
            setTimeout(
              () => (d.id.length > 12 ? reject(new Error('refused')) : resolve(null)),
              600,
            ),
          ),
        failed: (d) => `Could not change the tier for ${d.id}`,
      }),
    ],
  },
}
