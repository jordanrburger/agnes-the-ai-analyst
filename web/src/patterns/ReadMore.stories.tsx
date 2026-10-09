import type { Meta, StoryObj } from '@storybook/react-vite'
import { ReadMore } from './ReadMore'

const meta = {
  title: 'Patterns/ReadMore',
  component: ReadMore,
  args: {
    lines: 2,
    children: (
      <>
        <p>
          Sales orders is the source of truth for what customers bought and when. It covers every
          order from checkout to delivery, including line items, discounts and refunds, refreshed
          nightly from the order system.
        </p>
        <p>Use it with Finance ledger when you need recognized revenue rather than order value.</p>
      </>
    ),
  },
} satisfies Meta<typeof ReadMore>

export default meta
type Story = StoryObj<typeof meta>

export const Long: Story = {}

export const Short: Story = {
  args: { children: <p>Orders for the sales team, refreshed nightly.</p> },
}
