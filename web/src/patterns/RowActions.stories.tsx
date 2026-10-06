import type { Meta, StoryObj } from '@storybook/react-vite'
import { fn } from 'storybook/test'
import { RowActions } from './RowActions'

const meta = {
  title: 'Patterns/RowActions',
  component: RowActions,
  parameters: { layout: 'padded' },
  args: {
    actions: [
      { label: 'Detail', href: '#sales-orders', tone: 'primary' },
      { label: 'Edit', onClick: fn() },
      { label: 'Delete', tone: 'danger', onClick: fn() },
    ],
  },
} satisfies Meta<typeof RowActions>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = {}

export const WithIcons: Story = {
  args: {
    actions: [
      {
        label: 'Revoke',
        tone: 'danger',
        icon: (
          <svg width="12" height="12" viewBox="0 0 12 12" fill="none" stroke="currentColor">
            <path d="M2 2l8 8M10 2l-8 8" strokeWidth="1.5" strokeLinecap="round" />
          </svg>
        ),
        ariaLabel: 'Revoke token ci owned by jane.doe@example.com',
        title: 'Revoke token',
        onClick: fn(),
      },
    ],
  },
}

export const Disabled: Story = {
  args: {
    actions: [
      { label: 'Detail', href: '#marketing-analytics', disabled: true },
      {
        label: 'Delete',
        tone: 'danger',
        disabled: true,
        title: 'System groups cannot be deleted',
        onClick: fn(),
      },
    ],
  },
}

export const SingleAction: Story = {
  args: {
    actions: [{ label: 'Open', href: '#sales-orders' }],
  },
}
