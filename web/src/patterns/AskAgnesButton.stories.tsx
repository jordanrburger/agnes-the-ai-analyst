import type { Meta, StoryObj } from '@storybook/react-vite'
import { AskAgnesButton } from './AskAgnesButton'

const meta = {
  title: 'Patterns/AskAgnesButton',
  component: AskAgnesButton,
  args: { prompt: 'Make me a weekly revenue report' },
} satisfies Meta<typeof AskAgnesButton>

export default meta
type Story = StoryObj<typeof meta>

export const MakeOne: Story = {}

export const OwnLabel: Story = { args: { label: 'Ask Agnes to set one up' } }

export const OpensAChat: Story = {
  args: { prompt: undefined, href: '/chat?artifact=abc', label: 'Ask Agnes' } as never,
}
