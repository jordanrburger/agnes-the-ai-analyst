import type { Meta, StoryObj } from '@storybook/react-vite'
import { PromptList } from './PromptList'

const meta = {
  title: 'Patterns/PromptList',
  component: PromptList,
  args: {
    canChat: true,
    prompts: [
      'What were total sales last week?',
      'Which customers placed more than three orders this quarter?',
      'How long does an order take from checkout to delivery?',
    ],
  },
} satisfies Meta<typeof PromptList>

export default meta
type Story = StoryObj<typeof meta>

export const WithChat: Story = {}

export const WithoutChat: Story = {
  args: { canChat: false },
}
