import type { Meta, StoryObj } from '@storybook/react-vite'
import { fn } from 'storybook/test'
import { OverflowMenu } from './OverflowMenu'

const meta = {
  title: 'Patterns/OverflowMenu',
  component: OverflowMenu,
  args: {
    label: 'More actions for Sales orders',
    items: [
      { label: 'Manage in Admin', href: '#manage' },
      { label: 'Copy link', onSelect: fn() },
    ],
  },
} satisfies Meta<typeof OverflowMenu>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = {}

export const WithDangerItems: Story = {
  args: {
    label: 'More actions for Dana Novak',
    items: [
      { label: 'Reset password', onSelect: fn() },
      { label: 'Deactivate', onSelect: fn() },
      { label: 'Delete person', onSelect: fn(), danger: true },
    ],
  },
}
