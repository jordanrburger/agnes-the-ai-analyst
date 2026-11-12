import type { Meta, StoryObj } from '@storybook/react-vite'
import { expect, within } from 'storybook/test'
import { AppLink } from './AppLink'

const meta = {
  title: 'Patterns/AppLink',
  component: AppLink,
  args: { href: '/settings/chat', children: 'Open the chat settings' },
} satisfies Meta<typeof AppLink>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = {
  play: async ({ canvasElement }) => {
    await expect(within(canvasElement).getByRole('link')).toHaveAttribute('href', '/settings/chat')
  },
}
