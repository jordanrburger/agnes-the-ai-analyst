import type { Meta, StoryObj } from '@storybook/react-vite'
import { useState } from 'react'
import { fn } from 'storybook/test'
import { ConfirmAction } from './ConfirmAction'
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

function MenuThatOpensADialog() {
  const [open, setOpen] = useState(false)
  const [count, setCount] = useState(0)
  return (
    <div style={{ display: 'flex', gap: 12, alignItems: 'center' }}>
      <OverflowMenu
        label="More actions for Dana Novak"
        items={[{ label: 'Delete person', danger: true, onSelect: () => setOpen(true) }]}
      />
      <button type="button" onClick={() => setCount(count + 1)}>
        Clicked {count}
      </button>
      <ConfirmAction
        open={open}
        title="Delete Dana Novak?"
        confirmLabel="Delete"
        tone="danger"
        busy={false}
        onCancel={() => setOpen(false)}
        onConfirm={() => setOpen(false)}
      />
    </div>
  )
}

export const OpensADialog: Story = {
  render: () => <MenuThatOpensADialog />,
}

function RightClickBox() {
  const [open, setOpen] = useState(false)
  return (
    <div
      style={{ display: 'flex', alignItems: 'center', gap: 12, padding: 12, maxWidth: 320 }}
      onContextMenu={(event) => {
        event.preventDefault()
        setOpen(true)
      }}
    >
      <span style={{ flex: 1 }}>Right-click this row</span>
      <OverflowMenu
        label="More for Sales Watch"
        open={open}
        onOpenChange={setOpen}
        items={[
          { label: 'Mark as unread', onSelect: () => setOpen(false) },
          { label: 'Rename', onSelect: () => setOpen(false) },
          { label: 'Delete…', danger: true, onSelect: () => setOpen(false) },
        ]}
      />
    </div>
  )
}

export const ControlledOpen: Story = {
  parameters: {
    docs: {
      description: {
        story:
          '`open` + `onOpenChange` let a row open the same menu from outside, such as on right-click; the menu stays anchored to its ⋯ button. Items keep the menu open on select, so a controlled menu closes itself in `onSelect`.',
      },
    },
  },
  render: () => <RightClickBox />,
}

export const WithDescriptions: Story = {
  parameters: {
    docs: {
      description: {
        story:
          'An item with a `description` shows it as a muted second line under its label; the label names the item and the description is read as its description.',
      },
    },
  },
  args: {
    label: 'Switch between drafts',
    items: [
      { label: 'Your draft', description: 'sales--ana · 3 unpublished', onSelect: fn() },
      {
        label: "jana's draft",
        description: 'sales--jana · 2 changed files · read-only',
        onSelect: fn(),
      },
      { label: 'Live', description: 'read-only', onSelect: fn() },
    ],
  },
}

export const GenericTooltip: Story = {
  args: {
    label: 'More for Sales Watch',
    tooltip: 'More actions',
    items: [{ label: 'Rename', onSelect: () => {} }],
  },
}
