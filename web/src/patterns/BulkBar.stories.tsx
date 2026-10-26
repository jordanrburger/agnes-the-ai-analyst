import type { Meta, StoryObj } from '@storybook/react-vite'
import { useState } from 'react'
import { fn } from 'storybook/test'
import { BulkBar } from './BulkBar'
import { IndexBody } from './IndexBody'

const meta = {
  title: 'Patterns/BulkBar',
  component: BulkBar,
  parameters: { layout: 'padded' },
  args: {
    count: 3,
    label: 'Actions for selected chats',
    onClear: fn(),
    actions: [
      { label: 'Pin', onClick: fn() },
      { label: 'Archive', onClick: fn() },
      { label: 'Delete', tone: 'danger', onClick: fn() },
    ],
  },
} satisfies Meta<typeof BulkBar>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = {}

export const Busy: Story = { args: { busy: true } }

interface Row {
  id: string
  title: string
  owned: boolean
}

const ROWS: Row[] = [
  { id: 'a', title: 'Revenue by region', owned: true },
  { id: 'b', title: 'Churn deep dive', owned: true },
  { id: 'c', title: 'Shared: Q3 forecast', owned: false },
]

function WithSelectionDemo() {
  const [selected, setSelected] = useState<ReadonlySet<string>>(new Set(['a']))
  return (
    <>
      <IndexBody
        columns={[{ id: 'title', header: 'Chat', cell: (r: Row) => r.title }]}
        rows={ROWS}
        rowKey={(r) => r.id}
        state="ready"
        messages={{ loading: 'Loading…', empty: 'No chats.' }}
        selection={{
          selected,
          onChange: setSelected,
          label: (r) => `Select ${r.title}`,
          selectable: (r) => r.owned,
        }}
      />
      <BulkBar
        count={selected.size}
        label="Actions for selected chats"
        actions={[{ label: 'Archive', onClick: () => setSelected(new Set()) }]}
        onClear={() => setSelected(new Set())}
      />
    </>
  )
}

export const WithSelection: Story = { render: () => <WithSelectionDemo /> }

const MANY_ROWS: Row[] = Array.from({ length: 40 }, (_, index) => ({
  id: `row-${index}`,
  title: `Chat ${index + 1}`,
  owned: true,
}))

function ScrolledToEndDemo() {
  const [selected, setSelected] = useState<ReadonlySet<string>>(new Set(['row-39']))
  return (
    <>
      <IndexBody
        columns={[{ id: 'title', header: 'Chat', cell: (r: Row) => r.title }]}
        rows={MANY_ROWS}
        rowKey={(r) => r.id}
        state="ready"
        messages={{ loading: 'Loading…', empty: 'No chats.' }}
        selection={{
          selected,
          onChange: setSelected,
          label: (r) => `Select ${r.title}`,
          selectable: (r) => r.owned,
        }}
      />
      <BulkBar
        count={selected.size}
        label="Actions for selected chats"
        actions={[{ label: 'Archive', onClick: () => setSelected(new Set()) }]}
        onClear={() => setSelected(new Set())}
      />
    </>
  )
}

export const LastRowsStayReachable: Story = { render: () => <ScrolledToEndDemo /> }
