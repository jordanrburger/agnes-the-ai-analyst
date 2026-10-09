import type { Meta, StoryObj } from '@storybook/react-vite'
import { RelatedList } from './RelatedList'

const meta = {
  title: 'Patterns/RelatedList',
  component: RelatedList,
  args: {
    label: 'Pairs well with',
    items: [
      { href: '#orders', label: 'orders', kind: 'data', meta: 'Table' },
      { href: '#refunds', label: 'refunds', kind: 'data', meta: 'Table' },
      { href: '#sales', label: 'Sales orders', kind: 'data', meta: 'Data package' },
      { href: '#weekly', label: 'Weekly revenue', kind: 'recipe', meta: 'Recipe' },
    ],
  },
} satisfies Meta<typeof RelatedList>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = {}

export const Chips: Story = {
  args: { label: 'Touches tables', variant: 'chips' },
}

export const Inline: Story = {
  args: { label: 'Uses tables', variant: 'inline', lead: 'Uses' },
}
