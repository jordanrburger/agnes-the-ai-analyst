import { Badge } from '@keboola/design'
import type { Meta, StoryObj } from '@storybook/react-vite'
import { FactList } from './FactList'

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
