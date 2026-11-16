import type { Meta, StoryObj } from '@storybook/react-vite'
import { useState } from 'react'
import { CommandMenu, type CommandMenuItem } from './CommandMenu'

const items: CommandMenuItem[] = [
  { id: 'text', label: 'Text', group: 'Text' },
  { id: 'h1', label: 'Heading 1', group: 'Text', hint: '#' },
  { id: 'h2', label: 'Heading 2', group: 'Text', hint: '##' },
  { id: 'bullet', label: 'Bulleted list', group: 'Text', hint: '-' },
  { id: 'table', label: 'Table', group: 'Insert' },
  { id: 'divider', label: 'Divider', group: 'Insert', hint: '---' },
]

function Live({ list }: { list: CommandMenuItem[] }) {
  const [active, setActive] = useState<string | null>(list[0]?.id ?? null)
  return (
    <CommandMenu
      label="Insert a block"
      items={list}
      active={active}
      onActive={setActive}
      onPick={setActive}
      anchor={{ left: 24, top: 24, bottom: 44 }}
      emptyText="Nothing called “xyz”. Keep typing, or press Esc."
      footer={
        <>
          <span>↑↓ to move</span>
          <span>↵ to insert</span>
          <span>Esc to close</span>
        </>
      }
    />
  )
}

const meta = {
  title: 'Patterns/CommandMenu',
  component: Live,
} satisfies Meta<typeof Live>

export default meta
type Story = StoryObj<typeof meta>

export const Blocks: Story = { args: { list: items } }

export const DisabledInsideAList: Story = {
  args: {
    list: items.map((item) =>
      item.group === 'Insert'
        ? { ...item, disabledReason: 'Not available inside a list, quote or table.' }
        : item,
    ),
  },
}

export const NothingMatches: Story = { args: { list: [] } }
