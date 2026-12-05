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

export const ExternalInText: Story = {
  args: {
    href: 'https://example.com/orders',
    external: true,
    inText: true,
    children: 'the order export',
  },
  render: (args) => (
    <p style={{ width: 160 }}>
      Read it in <AppLink {...args} />.
    </p>
  ),
  play: async ({ canvasElement }) => {
    const link = within(canvasElement).getByRole('link')
    await expect(link).toHaveAttribute('target', '_blank')
    const mark = link.querySelector('.app-link__mark')
    await expect(mark?.querySelector('svg')).toBeTruthy()
  },
}
