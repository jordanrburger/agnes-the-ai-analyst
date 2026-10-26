import type { Meta, StoryObj } from '@storybook/react-vite'
import { useState } from 'react'
import { ChoiceList, type ChoiceListItem } from './ChoiceList'

type Plan = 'starter' | 'team' | 'enterprise'

const ITEMS: ChoiceListItem<Plan>[] = [
  { value: 'starter', title: 'Starter', description: 'One workspace and up to five people.' },
  { value: 'team', title: 'Team', description: 'Shared workspaces, groups and audit history.' },
  {
    value: 'enterprise',
    title: 'Enterprise with a longer name that wraps onto a second line',
    description: 'Single sign-on, data residency and a named contact.',
  },
]

function Picker() {
  const [value, setValue] = useState<Plan>('starter')
  return (
    <div style={{ maxWidth: 320 }}>
      <ChoiceList label="Plans" items={ITEMS} value={value} onChange={setValue} />
    </div>
  )
}

const meta = {
  title: 'Patterns/ChoiceList',
  component: ChoiceList,
  args: { label: 'Plans', items: ITEMS, value: 'starter', onChange: () => undefined },
  render: () => <Picker />,
} satisfies Meta<typeof ChoiceList<Plan>>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = {}

const CONNECTIONS: ChoiceListItem<string>[] = [
  'Production',
  'Staging',
  'Marketing',
  'Finance',
  'Sales Ops',
  'Customer Success',
  'Data Science',
  'Zürich office',
].map((name) => ({ value: name.toLowerCase(), title: name }))

function LongPicker() {
  const [value, setValue] = useState('production')
  return (
    <div style={{ maxWidth: 320 }}>
      <ChoiceList label="Connections" items={CONNECTIONS} value={value} onChange={setValue} />
    </div>
  )
}

export const WithQuickFilter: Story = { render: () => <LongPicker /> }
