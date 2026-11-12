import type { Meta, StoryObj } from '@storybook/react-vite'
import { PageSheet } from './PageSheet'

const meta = {
  title: 'Patterns/PageSheet',
  component: PageSheet,
  args: { title: 'Pricing policy 2026', seed: 'pricing', layout: 'text' },
  decorators: [
    (Story) => (
      <div style={{ width: 300 }}>
        <Story />
      </div>
    ),
  ],
} satisfies Meta<typeof PageSheet>

export default meta
type Story = StoryObj<typeof meta>

export const Lines: Story = {}

export const Summary: Story = {
  args: {
    summary: 'List prices rise 4% on 1 January. Discounts above 10% need the sales director.',
  },
}

export const Page: Story = {
  args: { title: 'Q3 revenue dashboard', seed: 'q3', layout: 'page' },
}
