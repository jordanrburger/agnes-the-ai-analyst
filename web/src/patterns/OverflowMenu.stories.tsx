import { DropdownMenu } from './DropdownMenu'
import { RepeatIcon, SparklesIcon, SplitIcon, UserIcon } from '@keboola/design/icons'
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

export const DisabledReasonOnAPhone: Story = {
  parameters: {
    viewport: { defaultViewport: 'mobile1' },
    docs: {
      description: {
        story:
          'A menu where an item is disabled with a `disabledReason` gets the same fixed width as a menu with descriptions, so the reason wraps instead of running off a phone screen, and it keeps 16 px from the screen edges.',
      },
    },
  },
  args: {
    label: 'Actions for Retired bot',
    items: [
      { label: 'Edit…', onSelect: fn() },
      {
        label: 'Rotate token…',
        disabled: true,
        disabledReason:
          'Its service account is deactivated, so a new token would not work. Activate it in People, under Service accounts.',
        onSelect: fn(),
      },
      { label: 'Resync…', onSelect: fn() },
    ],
  },
}

export const GroupedWithDescriptions: Story = {
  parameters: {
    docs: {
      description: {
        story:
          'A menu of things to add: `heading` starts a labelled group, `icon` leads the item and `description` is one muted line under its label. A disabled item shows its `disabledReason` in that line instead. A menu with descriptions has a fixed width, so the lines wrap.',
      },
    },
  },
  args: {
    label: 'Add a step after Draft summary',
    items: [
      {
        label: 'Agent step',
        heading: 'An agent does a task',
        icon: <SparklesIcon aria-hidden />,
        description: 'An agent works on a task with what you let it read.',
        onSelect: fn(),
      },
      {
        label: 'Person step',
        heading: 'A person answers or approves',
        separator: true,
        icon: <UserIcon aria-hidden />,
        description: 'Asks one person a question; the run waits for the answer.',
        onSelect: fn(),
      },
      {
        label: 'Decision',
        heading: 'Control the flow',
        separator: true,
        icon: <SplitIcon aria-hidden />,
        description: 'Runs different steps depending on a condition.',
        onSelect: fn(),
      },
      {
        label: 'Repeat',
        icon: <RepeatIcon aria-hidden />,
        description: 'Runs steps for each item of a list.',
        disabled: true,
        disabledReason: 'A loop cannot sit inside two other loops.',
      },
    ],
  },
}

export const FindInASubmenu: Story = {
  parameters: {
    docs: {
      description: {
        story:
          'A submenu of groups with `find`: the groups open their own submenu, and typing in the field lists the matching items under their group, across every group. Escape clears the search first and closes the submenu after. A group whose items are all unavailable sits last with the reason.',
      },
    },
  },
  args: {
    label: 'Add a step',
    items: [
      {
        label: 'Action',
        icon: <SparklesIcon aria-hidden />,
        description: 'Reads or changes something in another system.',
        find: 'Find an action',
        items: [
          {
            label: 'Jira',
            description: 'Create an issue',
            items: [
              { label: 'Create a Jira issue', description: 'Creates an issue.', onSelect: fn() },
            ],
          },
          {
            label: 'Linear',
            description: 'Read issues and comments, comment',
            items: [
              { label: 'Read Linear issues', description: 'Lists issues.', onSelect: fn() },
              { label: 'Comment on an issue', description: 'Adds a comment.', onSelect: fn() },
            ],
          },
          {
            label: 'Apps',
            description: 'Run a job of an app',
            disabled: true,
            disabledReason: 'Only a service workflow runs a job of an app.',
            items: [{ label: 'Run a job of an app', disabled: true }],
          },
        ],
      },
    ],
  },
}

export const WithHeader: Story = {
  args: {
    label: 'More actions',
    header: (
      <DropdownMenu.Group aria-label="React" className="tw:flex tw:items-center tw:gap-0.5">
        {['❤️', '👍', '👎'].map((emoji) => (
          <DropdownMenu.Item key={emoji} aria-label={`React with ${emoji}`} onSelect={fn()}>
            {emoji}
          </DropdownMenu.Item>
        ))}
      </DropdownMenu.Group>
    ),
    items: [
      { label: 'Reply', onSelect: fn() },
      { label: 'Copy', onSelect: fn() },
    ],
  },
}
