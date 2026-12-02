import { Badge, Button } from '@keboola/design'
import type { Meta, StoryObj } from '@storybook/react-vite'
import { useState } from 'react'
import { fn } from 'storybook/test'
import type { FacetSelection } from './facets'
import { DATASETS, DATASET_FACETS, formatRows, type Dataset } from './fixtures/catalog'
import type { Column } from './IndexBody'
import { IndexSection } from './IndexSection'

const MODE_COLOR = { local: 'green', remote: 'blue', materialized: 'purple' } as const

const COLUMNS: Column<Dataset>[] = [
  { id: 'name', header: 'Name', cell: (d) => <a href={`#${d.id}`}>{d.name}</a> },
  { id: 'owner', header: 'Owner', cell: (d) => d.owner },
  {
    id: 'mode',
    header: 'Query mode',
    cell: (d) => <Badge color={MODE_COLOR[d.mode]}>{d.mode}</Badge>,
  },
  { id: 'rows', header: 'Rows', cell: (d) => formatRows(d.rows), className: 'num' },
]

type SectionArgs = Parameters<typeof IndexSection<Dataset>>[0]

function Controlled({
  initialTerm = '',
  initialSelection = {},
  ...args
}: SectionArgs & { initialTerm?: string; initialSelection?: FacetSelection }) {
  const [term, setTerm] = useState(initialTerm)
  const [selection, setSelection] = useState<FacetSelection>(initialSelection)
  return (
    <IndexSection<Dataset>
      {...args}
      search={{
        label: 'Search datasets',
        placeholder: 'Search datasets…',
        value: term,
        onChange: setTerm,
        searchText: (d) => [d.name, d.owner],
      }}
      facets={{
        label: 'Filter datasets',
        list: DATASET_FACETS,
        selection,
        onChange: setSelection,
      }}
    />
  )
}

const meta = {
  title: 'Patterns/IndexSection',
  component: IndexSection<Dataset>,
  args: {
    title: 'Datasets',
    query: { data: DATASETS, isPending: false, isError: false },
    toolbarLabel: 'Search and filter datasets',
    count: { noun: 'dataset' },
    body: {
      columns: COLUMNS,
      rowKey: (d) => d.id,
      messages: {
        loading: 'Loading datasets…',
        empty: 'No datasets registered yet.',
        nothingFound: 'No datasets match these filters.',
        failed: 'Could not load datasets.',
      },
      rowActions: () => (
        <Button variant="secondary" size="small" onClick={fn()}>
          Open
        </Button>
      ),
    },
  },
  render: (args) => <Controlled {...args} />,
} satisfies Meta<typeof IndexSection<Dataset>>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = {}

export const WithMetaAndActions: Story = {
  args: {
    meta: '8 datasets',
    actions: (
      <Button variant="primary" size="small">
        Register dataset
      </Button>
    ),
  },
}

export const CustomResultsBody: Story = {
  args: {
    body: {
      results: (rows: Dataset[]) => (
        <ul>
          {rows.map((d) => (
            <li key={d.id}>
              <a href={`#${d.id}`}>{d.name}</a> — {d.owner}
            </li>
          ))}
        </ul>
      ),
      messages: {
        loading: 'Loading datasets…',
        empty: 'No datasets registered yet.',
        nothingFound: 'No datasets match these filters.',
        failed: 'Could not load datasets.',
      },
    },
  },
}

export const Filtered: Story = {
  render: (args) => (
    <Controlled {...args} initialSelection={{ domain: ['Marketing'], mode: ['remote'] }} />
  ),
}

export const NothingFoundInTable: Story = {
  render: (args) => <Controlled {...args} initialTerm="payroll" />,
}

export const NothingFoundBelowTable: Story = {
  args: { nothingFound: 'No datasets match these filters.' },
  render: (args) => <Controlled {...args} initialTerm="payroll" />,
}

export const Loading: Story = {
  args: { query: { isPending: true, isError: false } },
}

export const Failed: Story = {
  args: { query: { isPending: false, isError: true, error: new Error('Request failed') } },
}

export const Empty: Story = {
  args: {
    query: { data: [], isPending: false, isError: false },
    empty: (
      <div className="empty-state">
        <h3>No datasets yet</h3>
        <p>Register a table to make it available to analysts.</p>
      </div>
    ),
  },
}

function ServerNarrowed(args: SectionArgs) {
  const [term, setTerm] = useState('')
  const [remoteOnly, setRemoteOnly] = useState(false)
  const served = DATASETS.filter(
    (d) =>
      d.name.toLowerCase().includes(term.trim().toLowerCase()) &&
      (!remoteOnly || d.mode === 'remote'),
  )
  return (
    <IndexSection<Dataset>
      {...args}
      query={{ data: served, isPending: false, isError: false }}
      search={{
        label: 'Search datasets',
        placeholder: 'Search datasets…',
        value: term,
        onChange: setTerm,
        server: true,
      }}
      filter={{
        control: (
          <Button
            variant={remoteOnly ? 'primary' : 'secondary'}
            size="small"
            onClick={() => setRemoteOnly((v) => !v)}
          >
            Remote only
          </Button>
        ),
        active: remoteOnly,
      }}
      count={{ text: `${served.length} loaded — the server narrows the list` }}
    />
  )
}

export const ServerSideNarrowing: Story = {
  render: (args) => <ServerNarrowed {...args} />,
}

function ServerDebounced(args: SectionArgs) {
  const [term, setTerm] = useState('')
  const served = DATASETS.filter((d) => d.name.toLowerCase().includes(term.toLowerCase()))
  return (
    <IndexSection<Dataset>
      {...args}
      query={{ data: served, isPending: false, isError: false }}
      search={{
        label: 'Search datasets',
        placeholder: 'Search datasets…',
        value: term,
        onChange: setTerm,
        server: true,
        debounce: { maxLength: 40 },
      }}
      count={{ text: `${served.length} loaded — committed after a pause, at most 40 characters` }}
    />
  )
}

export const ServerSearchDebounced: Story = {
  render: (args) => <ServerDebounced {...args} />,
}
