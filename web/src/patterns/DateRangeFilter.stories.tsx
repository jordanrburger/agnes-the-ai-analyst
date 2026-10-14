import type { Meta, StoryObj } from '@storybook/react-vite'
import { useState } from 'react'
import { DateRangeFilter, type DateRangeValue } from './DateRangeFilter'

const meta = {
  title: 'Patterns/DateRangeFilter',
  component: DateRangeFilter,
} satisfies Meta<typeof DateRangeFilter>

export default meta
type Story = StoryObj<typeof meta>

function Controlled({ initial }: { initial: DateRangeValue }) {
  const [value, setValue] = useState(initial)
  return <DateRangeFilter value={value} onChange={setValue} />
}

export const Empty: Story = {
  args: { value: { since: '', until: '' }, onChange: () => {} },
  render: () => <Controlled initial={{ since: '', until: '' }} />,
}

export const Range: Story = {
  args: { value: { since: '2026-09-01', until: '2026-09-30' }, onChange: () => {} },
  render: () => <Controlled initial={{ since: '2026-09-01', until: '2026-09-30' }} />,
}

export const Disabled: Story = {
  args: { value: { since: '', until: '' }, onChange: () => {}, disabled: true },
}
