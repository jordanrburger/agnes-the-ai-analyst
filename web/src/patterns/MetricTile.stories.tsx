import type { Meta, StoryObj } from '@storybook/react-vite'
import { Button } from '@keboola/design'
import { ListRow } from './ListRow'
import {
  MetricTile,
  MetricTileAdd,
  MetricTileGrid,
  MetricTileNotice,
  MetricTileSuggested,
} from './MetricTile'

const meta = {
  title: 'Patterns/MetricTile',
  component: MetricTile,
  args: {
    label: 'Closed won this quarter',
    state: {
      kind: 'ready',
      value: '€1.36M',
      change: { movement: 'up', tone: 'good', text: '12.4% vs last quarter' },
      note: 'Three enterprise renewals closed early.',
    },
    href: '#',
    source: 'Revenue & pipeline',
    updated: '2026-10-21T07:30:00Z',
    onAsk: () => undefined,
    onRemove: () => undefined,
  },
} satisfies Meta<typeof MetricTile>

export default meta
type Story = StoryObj<typeof meta>

export const Ready: Story = {}

export const WithTrend: Story = {
  args: {
    label: 'Active accounts per day',
    state: {
      kind: 'ready',
      value: '412',
      change: { movement: 'down', tone: 'bad', text: '3.1% vs previous day' },
      spark: [380, 392, 401, 398, 420, 431, 425, 412],
    },
  },
}

export const Loading: Story = { args: { state: { kind: 'loading' } } }

export const Stale: Story = { args: { stale: true, updated: '2026-10-18T07:30:00Z' } }

export const LostAccess: Story = {
  args: {
    label: 'EBITDA margin',
    href: undefined,
    source: undefined,
    onRemove: undefined,
    state: {
      kind: 'unavailable',
      title: 'You can’t see this number anymore',
      message: 'Your access to the artifact it comes from ended.',
      action: <Button variant="secondary">Remove from Home</Button>,
    },
  },
}

export const QueryFailed: Story = {
  args: {
    label: 'Open invoices',
    state: {
      kind: 'unavailable',
      title: 'Couldn’t load',
      message: 'The query returned text where a number was expected',
      detail: 'Query error: Conversion Error: Could not convert string ’n/a’ to INT32',
      action: (
        <Button variant="secondary" size="small">
          Retry
        </Button>
      ),
    },
  },
}

export const Grid: Story = {
  render: (args) => (
    <MetricTileGrid label="Your numbers">
      <MetricTile {...args} />
      <MetricTile
        {...args}
        label="Open pipeline"
        state={{
          kind: 'ready',
          value: '€4.82M',
          change: { movement: 'up', tone: 'good', text: '6.1%' },
        }}
      />
      <MetricTile
        {...args}
        label="Open support tickets"
        state={{
          kind: 'ready',
          value: '37',
          change: { movement: 'up', tone: 'bad', text: '9 more than last week' },
        }}
      />
      <MetricTile {...args} state={{ kind: 'loading' }} />
      <MetricTileSuggested
        label="Daily overdue invoices"
        value="31,200 EUR"
        href="#"
        from="From Daily overdue invoices"
        at="2026-10-15T07:30:00Z"
        change={{ movement: 'up', tone: 'neutral', text: '37% vs last report' }}
        stale
        tagHint="The latest run failed, so this is from the last report that finished"
      />
      <MetricTileNotice
        title="2 numbers are waiting for approval"
        hint="An admin approves each artifact’s live data before its numbers show."
      />
      <MetricTileAdd
        label="Add a number"
        hint="From any artifact with live data"
        onClick={() => undefined}
      />
      <MetricTileAdd
        label="Add a number"
        actions={[
          { label: 'Pick one', onClick: () => undefined },
          { label: 'Ask Agnes', onClick: () => undefined, ask: true },
        ]}
      />
    </MetricTileGrid>
  ),
}

export const Selectable: Story = {
  args: {
    href: undefined,
    onAsk: undefined,
    onRemove: undefined,
    select: { pressed: false, onToggle: () => undefined },
  },
}

export const Selected: Story = {
  args: {
    href: undefined,
    onAsk: undefined,
    onRemove: undefined,
    select: { pressed: true, onToggle: () => undefined },
  },
}

export const UnpinnableWithFix: Story = {
  args: {
    label: 'Failed loads',
    href: undefined,
    onAsk: undefined,
    onRemove: undefined,
    source: 'Pipeline health',
    select: { pressed: false, onToggle: () => undefined, disabled: true },
    state: {
      kind: 'unavailable',
      title: 'Can’t pin this number yet',
      message: 'The query returned text where a number was expected',
      hint: 'Dana Novak, its owner, can fix it.',
      technical: 'Query error: Conversion Error: Could not convert string ’n/a’ to INT32',
      action: (
        <Button variant="secondary" size="small">
          Open artifact
        </Button>
      ),
    },
  },
}

export const WithMonitoringSnapshot: Story = {
  args: {
    after: (
      <ListRow
        title="Finance · Shared assessment"
        sub="Monitoring snapshot €1.30M · Assessed earlier today. Costs need attention."
        onClick={() => undefined}
      />
    ),
  },
}

export const SameNameOnHome: Story = {
  render: (args) => (
    <div className="landing-page">
      <MetricTileGrid label="Your numbers">
        <MetricTile {...args} label="Revenue" source="Finance weekly" showSource />
        <MetricTile {...args} label="Revenue" source="Sales pipeline" showSource />
      </MetricTileGrid>
    </div>
  ),
}
