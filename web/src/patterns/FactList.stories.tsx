import { Badge } from '@keboola/design'
import type { Meta, StoryObj } from '@storybook/react-vite'
import { AccessCell } from './AccessCell'
import { FactList } from './FactList'
import { StatusMark } from './StatusMark'

const meta = {
  title: 'Patterns/FactList',
  component: FactList,
  args: {
    facts: [
      { label: 'Name', value: 'Sales orders' },
      { label: 'Owner', value: 'jane.doe@example.com' },
      { label: 'Query mode', value: 'local' },
      { label: 'Rows', value: '1,284,310' },
      { label: 'Last synced', value: '2026-10-05 06:12' },
    ],
  },
} satisfies Meta<typeof FactList>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = {}

export const Grid: Story = {
  args: { layout: 'grid' },
}

export const Stacked: Story = {
  args: { layout: 'stacked' },
}

export const WrapLabels: Story = {
  args: {
    wrapLabels: true,
    facts: [
      { label: 'crm_salesforce_opportunity_line_items_daily_snapshot_history', value: '1,204' },
      { label: 'finance.ledger_entries', value: '312' },
      { label: 'Ad-hoc SQL', value: '18' },
    ],
  },
}

export const WarnTone: Story = {
  args: {
    facts: [
      { label: 'Name', value: 'Marketing analytics' },
      { label: 'Owner', value: 'john.smith@example.com' },
      { label: 'Last synced', value: 'Failed 3 hours ago', tone: 'warn' },
    ],
  },
}

export const RichValues: Story = {
  args: {
    facts: [
      { label: 'Status', value: <Badge color="green">Active</Badge> },
      { label: 'Source', value: <code>finance.ledger_entries</code> },
      { label: 'Documentation', value: <a href="#docs">Finance ledger guide</a> },
      { label: 'Tag', value: 'core', key: 'tag-core' },
      { label: 'Tag', value: 'monthly', key: 'tag-monthly' },
    ],
  },
}

export const Properties: Story = {
  render: () => (
    <FactList
      layout="properties"
      label="Properties"
      facts={[
        {
          label: 'Status',
          value: <StatusMark tone="ready" label="Final" />,
          edit: {
            kind: 'menu',
            current: 'final',
            options: [
              { value: 'draft', label: 'Draft' },
              { value: 'final', label: 'Final' },
            ],
            onChange: () => {},
          },
        },
        {
          label: 'Access',
          bare: true,
          value: <AccessCell level="groups" label="Selected people" onChange={() => {}} />,
        },
        { label: 'Owner', value: 'You' },
        {
          label: 'Tags',
          edit: {
            kind: 'tags',
            tags: ['finance'],
            tagCounts: [{ tag: 'finance', count: 3 }],
            onChange: () => Promise.resolve(),
          },
        },
        { label: 'Docs', value: <a href="#docs">Finance guide</a> },
      ]}
    />
  ),
}
