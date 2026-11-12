import type { Meta, StoryObj } from '@storybook/react-vite'
import { IndexCardLink } from './IndexCardLink'

const meta = {
  title: 'Patterns/IndexCardLink',
  component: IndexCardLink,
  args: {
    href: '#getting-started',
    title: 'Getting started',
    description: 'What to do in your first ten minutes, and where everything lives.',
  },
} satisfies Meta<typeof IndexCardLink>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = {}

export const WithDetail: Story = {
  args: {
    detail: '…attach files to a conversation and share the result…',
  },
}

export const TitleOnly: Story = {
  args: { description: undefined },
}

export const LongUnbrokenTitle: Story = {
  args: {
    title: 'rcqa_gh_39374047592_1_up_northwind_support_model',
    description: 'Customer support tickets linked to customers and orders.',
  },
  decorators: [
    (Story) => (
      <div style={{ width: 280 }}>
        <Story />
      </div>
    ),
  ],
}
