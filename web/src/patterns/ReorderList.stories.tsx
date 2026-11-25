import type { Meta, StoryObj } from '@storybook/react-vite'
import { useState } from 'react'
import { ReorderList, type ReorderItem } from './ReorderList'

const start: ReorderItem[] = [
  { id: 'a', title: 'Expense policy 2026', href: '#', menu: [{ label: 'Remove', danger: true }] },
  { id: 'b', title: 'Travel rules', href: '#' },
  { id: 'c', title: 'Q3 2026 spend review', href: '#' },
]

function Live() {
  const [items, setItems] = useState(start)
  return (
    <ReorderList
      label="Documents in this space"
      items={items}
      onMove={(from, to) => {
        const next = [...items]
        const [item] = next.splice(from, 1)
        if (item) next.splice(to, 0, item)
        setItems(next)
      }}
    />
  )
}

const meta = {
  title: 'Patterns/ReorderList',
  component: ReorderList,
  args: { label: 'Documents in this space', items: start },
  decorators: [(Story) => <div style={{ width: 420 }}>{Story()}</div>],
} satisfies Meta<typeof ReorderList>

export default meta
type Story = StoryObj<typeof meta>

export const Reorderable: Story = { render: () => <Live /> }
export const ReadOnly: Story = {}
export const Empty: Story = { args: { items: [], empty: 'No documents yet. Add the first one.' } }
