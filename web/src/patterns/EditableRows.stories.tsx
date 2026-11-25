import { Badge } from '@keboola/design'
import type { Meta, StoryObj } from '@storybook/react-vite'
import { useState } from 'react'
import { expect, fn, userEvent, within } from 'storybook/test'
import {
  DetailPage,
  EditableRows,
  StateView,
  type EditableChoice,
  type EditableColumn,
  type EditableRowEntry,
  type QueryLike,
} from '.'
import { loaded } from './fixtures/archetypes'
import { useFormSections, type FormValues } from './FormPage'

interface ToolProposal {
  name: string
  description: string
  suggested: 'materialize' | 'passthrough' | 'skip'
  registered: boolean
}

interface McpSource {
  name: string
  url: string
  proposals: ToolProposal[]
}

const SOURCE: McpSource = {
  name: 'Orders MCP',
  url: 'https://mcp.example.com/sse',
  proposals: [
    {
      name: 'list_orders',
      description: 'Returns orders created in a date range.',
      suggested: 'materialize',
      registered: false,
    },
    {
      name: 'search_docs',
      description: 'Full-text search over the help center.',
      suggested: 'passthrough',
      registered: false,
    },
    {
      name: 'refund_order',
      description: 'Issues a refund for one order.',
      suggested: 'skip',
      registered: true,
    },
  ],
}

const SAFE_NAME = /^[a-z][a-z0-9_]{0,62}$/

const COLUMNS: EditableColumn[] = [
  {
    id: 'mode',
    header: 'Mode',
    kind: 'choice',
    options: [
      { value: 'materialize', label: 'Materialize' },
      { value: 'passthrough', label: 'Passthrough' },
      { value: 'skip', label: 'Skip' },
    ],
  },
  {
    id: 'exposed',
    header: 'Exposed name',
    kind: 'text',
    enabledWhen: (values) => values.mode !== 'skip',
    validate: (value, _values, all) => {
      if (!SAFE_NAME.test(value)) return 'Lowercase letters, digits and _, starting with a letter.'
      const uses = all.filter((other) => other.mode !== 'skip' && other.exposed === value)
      return uses.length > 1 ? `${value} is chosen for two tools.` : undefined
    },
  },
  {
    id: 'schedule',
    header: 'Schedule',
    kind: 'text',
    placeholder: '0 */6 * * *',
    enabledWhen: (values) => values.mode === 'materialize',
    validate: (value) => (value.trim() ? undefined : 'A materialized tool needs a cron schedule.'),
  },
]

interface McpSourcePageProps {
  query: QueryLike<McpSource>
  onSaveSecret: (values: FormValues) => Promise<unknown>
  onSaveTools: (entries: EditableRowEntry<ToolProposal>[]) => Promise<unknown>
}

function McpSourcePage({ query, onSaveSecret, onSaveTools }: McpSourcePageProps) {
  const forms = useFormSections()
  return (
    <DetailPage
      query={query}
      header={(source) => ({ eyebrow: 'MCP source', title: source.name, subtitle: source.url })}
      sections={(source) => [
        {
          id: 'secret',
          title: 'Vault secret',
          meta: 'Sent as the bearer token on every call to this source.',
          body: forms.body(
            {
              id: 'secret',
              title: 'Vault secret',
              fields: [{ kind: 'secret', name: 'secret', label: 'Secret', state: 'set' }],
              values: { secret: null },
              submitLabel: 'Set or rotate',
              onSubmit: onSaveSecret,
            },
            source.name,
          ),
        },
        {
          id: 'discover',
          title: 'Discover tools',
          meta: 'Choose how each tool the server offers reaches analysts.',
          body: (
            <EditableRows<ToolProposal>
              label="Discovered tools"
              rows={source.proposals}
              rowKey={(tool) => tool.name}
              rowLabel={(tool) => tool.name}
              describe={{
                header: 'Tool',
                cell: (tool) => (
                  <>
                    <code>{tool.name}</code> {tool.registered && <Badge>Registered</Badge>}
                    <div>{tool.description}</div>
                  </>
                ),
              }}
              columns={COLUMNS}
              initial={(tool) => ({
                mode: tool.registered ? 'skip' : tool.suggested,
                exposed: tool.name,
                schedule: '',
              })}
              submitLabel="Save selected tools"
              busyLabel="Saving…"
              empty={<StateView state="empty" message="The server offers no tools." />}
              onSubmit={onSaveTools}
              onDirtyChange={(dirty) => forms.onDirtyChange('discover', dirty)}
            />
          ),
        },
      ]}
      loading={<StateView state="loading" message="Loading the source…" />}
      notFound={<StateView state="empty" message="No such source." />}
    >
      {forms.guard}
    </DetailPage>
  )
}

const meta = {
  title: 'Patterns/EditableRows',
  component: McpSourcePage,
  parameters: { chrome: 'admin' },
  args: {
    query: loaded(SOURCE),
    onSaveSecret: fn(() => Promise.resolve()),
    onSaveTools: fn(() => Promise.resolve()),
  },
} satisfies Meta<typeof McpSourcePage>

export default meta
type Story = StoryObj<typeof meta>

export const Populated: Story = {}

export const Empty: Story = {
  args: { query: loaded({ ...SOURCE, proposals: [] }) },
}

export const InvalidCells: Story = {
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await userEvent.click(canvas.getByRole('button', { name: 'Save selected tools' }))
    await expect(canvas.getByText('Fix 1 field before saving.')).toBeInTheDocument()
  },
}

export const SaveFailed: Story = {
  args: {
    onSaveTools: fn(() => Promise.reject(new Error('The exposed name list_orders is taken.'))),
  },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await userEvent.type(
      canvas.getByRole('textbox', { name: 'Schedule for list_orders' }),
      '0 */6 * * *',
    )
    await userEvent.click(canvas.getByRole('button', { name: 'Save selected tools' }))
    await expect(
      await canvas.findByText('The exposed name list_orders is taken.'),
    ).toBeInTheDocument()
  },
}

interface Relationship {
  key: string
  name: string
  from: string
  to: string
  evidence: boolean
}

const ENTITY_TYPES = [
  'Customer',
  'Order',
  'Product',
  'Invoice',
  'Shipment',
  'Supplier',
  'Warehouse',
].map((label) => ({ value: label.toLowerCase(), label }))

const RELATIONSHIP_COLUMNS: EditableColumn[] = [
  {
    id: 'name',
    header: 'Name',
    kind: 'text',
    placeholder: 'places',
    validate: (value) => (value.trim() ? undefined : 'Name the relationship.'),
  },
  { id: 'from', header: 'From', kind: 'select', options: ENTITY_TYPES, placeholder: 'Type' },
  {
    id: 'to',
    header: 'To',
    kind: 'select',
    options: (values) => ENTITY_TYPES.filter((type) => type.value !== values.from),
    placeholder: 'Type',
    validate: (value) => (value ? undefined : 'Pick a type.'),
  },
  { id: 'evidence', header: 'Evidence required', kind: 'toggle' },
]

const RELATIONSHIPS: Relationship[] = [
  { key: 'places', name: 'places', from: 'customer', to: 'order', evidence: true },
  { key: 'contains', name: 'contains', from: 'order', to: 'product', evidence: false },
]

function RelationshipRows({ rows }: { rows: Relationship[] }) {
  return (
    <EditableRows<Relationship>
      label="Relationships"
      rows={rows}
      rowKey={(row) => row.key}
      rowLabel={(row) => row.name || row.key}
      columns={RELATIONSHIP_COLUMNS}
      initial={(row) => ({
        name: row.name,
        from: row.from,
        to: row.to,
        evidence: row.evidence ? 'true' : 'false',
      })}
      submitLabel="Save draft"
      empty={<p>No relationships yet.</p>}
      add={{
        label: 'Add relationship',
        create: (entries) => ({
          key: `new_relationship_${entries.length + 1}`,
          name: '',
          from: '',
          to: '',
          evidence: true,
        }),
      }}
      removable
      onSubmit={() => Promise.resolve()}
    />
  )
}

export const AddAndRemove: Story = {
  render: () => <RelationshipRows rows={RELATIONSHIPS} />,
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await userEvent.click(canvas.getByRole('button', { name: 'Remove contains' }))
    await userEvent.click(canvas.getByRole('button', { name: 'Add relationship' }))
    await userEvent.click(canvas.getByRole('button', { name: 'Save draft' }))
    await expect(canvas.getByText('Fix 2 fields before saving.')).toBeInTheDocument()
  },
}

export const EmptyWithAdd: Story = {
  render: () => <RelationshipRows rows={[]} />,
}

function LiveRelationshipRows() {
  const [summary, setSummary] = useState('')
  return (
    <>
      <EditableRows<Relationship>
        label="Relationships"
        rows={RELATIONSHIPS}
        rowKey={(row) => row.key}
        rowLabel={(row) => row.name || row.key}
        columns={RELATIONSHIP_COLUMNS}
        initial={(row) => ({
          name: row.name,
          from: row.from,
          to: row.to,
          evidence: row.evidence ? 'true' : 'false',
        })}
        removable
        onChange={(entries, invalid) => setSummary(`${entries.length} rows, ${invalid} to fix`)}
      />
      <p>{summary}</p>
    </>
  )
}

export const LiveWithoutSave: Story = {
  render: () => <LiveRelationshipRows />,
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await expect(canvas.queryByRole('button', { name: 'Save draft' })).toBeNull()
    await userEvent.click(canvas.getByRole('button', { name: 'Remove contains' }))
    await expect(canvas.getByText(`${RELATIONSHIPS.length - 1} rows, 0 to fix`)).toBeInTheDocument()
  },
}

function FilteredDraftExample() {
  const [search, setSearch] = useState('')
  const [rows] = useState(() =>
    Array.from({ length: 8 }, (_, index) => ({
      id: `member-${index}`,
      title: `Artifact ${index + 1}`,
    })),
  )
  return (
    <EditableRows
      label="Collection members"
      rows={rows}
      rowKey={(row) => row.id}
      rowLabel={(row) => row.title}
      describe={{ header: 'Artifact', cell: (row) => row.title }}
      columns={[{ id: 'group', header: 'Group', kind: 'text' }]}
      initial={() => ({ group: '' })}
      search={{
        value: search,
        onChange: setSearch,
        searchText: (row, values) => [row.title, values.group ?? ''],
      }}
      onSubmit={async () => undefined}
      submitLabel="Save collection"
    />
  )
}

export const FilteredDraft: Story = {
  render: () => <FilteredDraftExample />,
}

export const IndependentRowActions: Story = {
  render: () => (
    <EditableRows
      label="Collection documents"
      rows={SOURCE.proposals}
      rowKey={(row) => row.name}
      rowLabel={(row) => row.name}
      describe={{ header: 'Document', cell: (row) => row.description }}
      columns={COLUMNS}
      initial={(row) => ({ mode: row.suggested, exposed: row.name, schedule: '' })}
      disabled
      rowActions={{
        label: (row) => `Actions for ${row.name}`,
        menu: (row) => [{ label: 'Manage', href: `/sources/${encodeURIComponent(row.name)}` }],
      }}
    />
  ),
}

const AUDIENCE_GROUPS: EditableChoice[] = [
  { value: 'okta:00g1abcd', label: 'Finance', detail: 'team_finance' },
  { value: 'okta:00g2efgh', label: 'Sales', detail: 'team_sales' },
  { value: 'support', label: 'Support' },
]

interface ColumnMask {
  key: string
  column: string
  groups: string
}

const MASK_COLUMNS: EditableColumn[] = [
  { id: 'column', header: 'Column', kind: 'text' },
  {
    id: 'groups',
    header: 'Reveal to groups',
    kind: 'multi',
    options: AUDIENCE_GROUPS,
    placeholder: 'Add a group',
    allowCreate: true,
  },
]

export const MultiValueColumn: Story = {
  render: () => (
    <EditableRows<ColumnMask>
      label="Column masks"
      rows={[{ key: 'email', column: 'email', groups: 'okta:00g1abcd\nsupport' }]}
      rowKey={(row) => row.key}
      rowLabel={(row) => row.column}
      columns={MASK_COLUMNS}
      initial={(row) => ({ column: row.column, groups: row.groups })}
      onSubmit={async () => undefined}
      submitLabel="Save masks"
    />
  ),
}
