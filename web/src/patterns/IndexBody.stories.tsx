import { Badge, Button } from '@keboola/design'
import type { Meta, StoryObj } from '@storybook/react-vite'
import { fn } from 'storybook/test'
import { IndexBody, IndexResults, type Column } from './IndexBody'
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

export const CustomResults: Story = {
  render: () => (
    <IndexResults<Dataset>
      rows={DATASETS.slice(0, 3)}
      state="ready"
      messages={{ loading: 'Loading…', empty: 'No datasets.' }}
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
