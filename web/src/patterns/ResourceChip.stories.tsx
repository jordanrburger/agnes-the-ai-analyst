import type { Meta, StoryObj } from '@storybook/react-vite'
import { useState } from 'react'
import { KindGlyph } from './KindGlyph'
import { ResourceChip, ResourceGroup, type ResourceKind } from './ResourceChip'

const KINDS: { kind: ResourceKind; name: string }[] = [
  { kind: 'data', name: 'Sales pipeline' },
  { kind: 'table', name: 'orders' },
  { kind: 'collection', name: 'Close checklist' },
  { kind: 'skill', name: 'SQL helper' },
  { kind: 'plugin', name: 'Finance toolkit' },
  { kind: 'connection', name: 'Linear' },
  { kind: 'memory', name: 'Revenue rules' },
  { kind: 'metric', name: 'Monthly recurring revenue' },
  { kind: 'app', name: 'Churn explorer' },
  { kind: 'agent', name: 'Pipeline digest' },
  { kind: 'recipe', name: 'Quarter close' },
  { kind: 'group', name: 'Finance' },
]

const row = { display: 'flex', flexWrap: 'wrap', gap: 6, alignItems: 'center' } as const
const stack = { display: 'grid', gap: 16 } as const

const meta = {
  title: 'Patterns/ResourceChip',
  component: ResourceChip,
  args: { kind: 'data', name: 'Sales pipeline', href: '#sales' },
  argTypes: {
    kind: { control: 'select', options: KINDS.map((k) => k.kind) },
    state: { control: 'select', options: ['ok', 'warning', 'broken', 'pending'] },
    size: { control: 'inline-radio', options: ['sm', 'md'] },
  },
} satisfies Meta<typeof ResourceChip>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = {}

export const EveryKind: Story = {
  render: () => (
    <div style={stack}>
      {(['md', 'sm'] as const).map((size) => (
        <div key={size} style={row}>
          {KINDS.map((k) => (
            <ResourceChip key={k.kind} {...k} size={size} href={`#${k.kind}`} />
          ))}
        </div>
      ))}
    </div>
  ),
}

export const LinkedAndStatic: Story = {
  render: () => (
    <div style={row}>
      <ResourceChip kind="data" name="Sales pipeline" href="#sales" />
      <ResourceChip kind="skill" name="Installed from the store" />
    </div>
  ),
}

export const States: Story = {
  render: () => (
    <div style={row}>
      <ResourceChip kind="connection" name="Keboola" href="#keboola" state="ok" />
      <ResourceChip
        kind="connection"
        name="Linear"
        href="#linear"
        state="warning"
        stateLabel="Not connected for you. Connect it"
        fixHref="#connect-linear"
      />
      <ResourceChip
        kind="connection"
        name="HubSpot"
        href="#hubspot"
        state="broken"
        stateLabel="Your sign-in expired. Reconnect it"
        fixHref="#reconnect-hubspot"
      />
      <ResourceChip
        kind="collection"
        name="1 collection you can’t see"
        state="pending"
        stateLabel="Shared with Dana, not with you. Ask Dana or an admin for access."
      />
    </div>
  ),
}

export const FixInPlace: Story = {
  parameters: {
    docs: {
      description: {
        story:
          'With `onFix`, a plain click on a chip with a problem runs the fix where the reader is (the agent panel puts the sign-in card in the conversation) instead of following `fixHref`; a modified or middle click still opens `fixHref`.',
      },
    },
  },
  render: () => (
    <div style={row}>
      <ResourceChip
        kind="connection"
        name="Slack"
        state="warning"
        stateLabel="Not connected for you. Connect it"
        fixHref="#connect-slack"
        onFix={() => undefined}
      />
    </div>
  ),
}

export const ActsAsOwner: Story = {
  parameters: {
    docs: {
      description: {
        story:
          'A connection that uses the owner’s account for the person viewing. Calm and static: it is how the agent works, not a problem to fix.',
      },
    },
  },
  render: () => (
    <div style={row}>
      <ResourceChip kind="connection" name="Keboola" actsAs="Dana" logo={{ seed: 'keboola' }} />
      <ResourceChip kind="connection" name="Salesforce" size="sm" actsAs="Dana" />
    </div>
  ),
}

export const WithLogo: Story = {
  render: () => (
    <div style={row}>
      <ResourceChip
        kind="connection"
        name="Linear"
        href="#linear"
        logo={{ src: '/static/icons/mcp/linear.svg' }}
      />
      <ResourceChip kind="app" name="Churn explorer" href="#app" logo={{ seed: 'churn' }} />
      <ResourceChip kind="connection" name="Linear" size="sm" logo={{ src: '/missing.svg' }} />
    </div>
  ),
}

export const Neutral: Story = {
  parameters: {
    docs: {
      description: {
        story:
          '`neutral` with `size="sm"` in a dense list (an agent\'s Works with): the glyph keeps its shape in muted ink, so only a chip with a problem carries colour.',
      },
    },
  },
  render: () => (
    <div style={row}>
      <ResourceChip kind="data" name="Finance ledger" size="sm" neutral href="#ledger" />
      <ResourceChip kind="collection" name="Close checklist" size="sm" neutral href="#close" />
      <ResourceChip kind="skill" name="SQL helper" size="sm" neutral />
      <ResourceChip
        kind="connection"
        name="Keboola"
        size="sm"
        neutral
        state="broken"
        stateLabel="Your sign-in expired. Reconnect it"
        fixHref="#reconnect"
      />
    </div>
  ),
}

export const More: Story = {
  render: function MoreStory() {
    const [open, setOpen] = useState(false)
    const names = ['orders', 'refunds', 'invoices', 'customers', 'products', 'regions']
    const shown = open ? names : names.slice(0, 2)
    return (
      <div style={row}>
        {shown.map((name) => (
          <ResourceChip key={name} kind="table" name={name} href={`#${name}`} />
        ))}
        <ResourceChip.More
          count={names.length - 2}
          expanded={open}
          onClick={() => setOpen(!open)}
        />
        <ResourceChip.More count={12} href="#all-tables" />
      </div>
    )
  },
}

function AgentPanel() {
  return (
    <div style={{ display: 'grid', gap: 12 }}>
      <ResourceGroup label="Data packages & tables" icon={<KindGlyph kind="data" />}>
        <ResourceChip kind="data" name="Sales pipeline" href="#sales" />
        <ResourceChip kind="table" name="orders" href="#orders" />
        <ResourceChip
          kind="data"
          name="1 data package you can’t see"
          state="pending"
          stateLabel="Shared with Dana, not with you. Ask Dana or an admin for access."
        />
      </ResourceGroup>
      <ResourceGroup label="Files" icon={<KindGlyph kind="collection" />}>
        <ResourceChip kind="collection" name="Close checklist" href="#close" />
      </ResourceGroup>
      <ResourceGroup label="Skills" icon={<KindGlyph kind="skill" />}>
        <ResourceChip kind="skill" name="SQL helper" href="#sql" />
        <ResourceChip kind="skill" name="Forecasting" />
      </ResourceGroup>
      <ResourceGroup label="Connections" icon={<KindGlyph kind="connection" />}>
        <ResourceChip kind="connection" name="Keboola" href="#keboola" />
        <ResourceChip
          kind="connection"
          name="Linear"
          href="#linear"
          state="warning"
          stateLabel="Not connected for you. Connect it"
          fixHref="#connect"
        />
      </ResourceGroup>
      <ResourceGroup label="Memory" icon={<KindGlyph kind="memory" />}>
        <ResourceChip kind="memory" name="Revenue rules" href="#memory" />
      </ResourceGroup>
    </div>
  )
}

export const Group: Story = {
  render: () => <AgentPanel />,
}

export const GroupBare: Story = {
  render: () => (
    <section aria-labelledby="person-groups">
      <h3 id="person-groups">Groups</h3>
      <ResourceGroup label="Groups" bare>
        <ResourceChip kind="group" name="Sales EMEA" href="#sales-emea" />
        <ResourceChip kind="group" name="Finance" href="#finance" />
        <ResourceChip kind="group" name="Prague office" href="#prague" />
      </ResourceGroup>
    </section>
  ),
}

export const NarrowContainer: Story = {
  render: () => (
    <div style={{ width: 360, resize: 'horizontal', overflow: 'auto' }}>
      <AgentPanel />
    </div>
  ),
}
