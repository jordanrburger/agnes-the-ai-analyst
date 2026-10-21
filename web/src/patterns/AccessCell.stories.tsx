import type { Meta, StoryObj } from '@storybook/react-vite'
import { AccessCell } from './AccessCell'

const meta = {
  title: 'Patterns/AccessCell',
  component: AccessCell,
  args: { level: 'private', label: 'Private' },
} satisfies Meta<typeof AccessCell>

export default meta
type Story = StoryObj<typeof meta>

export const Private: Story = {}

export const Levels: Story = {
  render: () => (
    <div style={{ display: 'grid', gap: 8 }}>
      <AccessCell level="private" label="Private" />
      <AccessCell level="groups" label="Groups" />
      <AccessCell level="everyone" label="Everyone" />
      <AccessCell level="public" label="Public link" />
    </div>
  ),
}

export const Changeable: Story = {
  args: {
    level: 'groups',
    label: 'Finance, Sales',
    tooltip: 'Change who can see it',
    actionLabel: 'Sharing: Finance, Sales. Share',
    onChange: () => {},
  },
}

export const MenuAction: Story = {
  args: {
    level: 'groups',
    label: 'Groups',
    actionLabel: 'Sharing: Groups. Actions',
    menu: [{ label: 'Make private', onSelect: () => {} }],
  },
}

export const WithDetail: Story = {
  args: {
    level: 'private',
    label: 'Private',
    detail: 'Only the owner can open it.',
  },
}

export const Sizes: Story = {
  render: () => (
    <div style={{ display: 'grid', gap: 8 }}>
      {(['cell', 'inline', 'panel', 'header'] as const).map((size) => (
        <AccessCell
          key={size}
          level="groups"
          label="Finance, Sales"
          size={size}
          onChange={() => {}}
          actionLabel="Share"
        />
      ))}
    </div>
  ),
}
