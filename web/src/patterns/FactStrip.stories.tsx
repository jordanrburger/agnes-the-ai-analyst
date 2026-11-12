import type { Meta, StoryObj } from '@storybook/react-vite'
import { FactStrip } from './FactStrip'

const meta = {
  title: 'Patterns/FactStrip',
  component: FactStrip,
  args: {
    label: 'At a glance',
    facts: [
      { label: 'Tables', value: '4' },
      { label: 'Size', value: '312.4 MB' },
      { label: 'Updated', value: 'Today', hint: 'Sep 20, 2026, 02:14' },
      { label: 'Owner', value: 'Jane Doe', hint: 'Revenue Operations' },
      { label: 'Category', value: 'Sales' },
    ],
  },
} satisfies Meta<typeof FactStrip>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = {}

export const ShapeOfData: Story = {
  args: {
    label: 'Shape of the data',
    facts: [
      { label: 'Grain', value: 'One row per order' },
      { label: 'History', value: 'Full history since 2024' },
      { label: 'Partition', value: <code>order_date</code> },
    ],
  },
}
