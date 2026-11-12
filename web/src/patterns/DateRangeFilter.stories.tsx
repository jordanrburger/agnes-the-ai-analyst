import type { Meta, StoryObj } from '@storybook/react-vite'
import { useState } from 'react'
import { DateRangeFilter, type DateRangeFilterProps, type DateRangeValue } from './DateRangeFilter'

const meta = {
  title: 'Patterns/DateRangeFilter',
  component: DateRangeFilter,
} satisfies Meta<typeof DateRangeFilter>

export default meta
type Story = StoryObj<typeof meta>

function Controlled({
  initial,
  presets,
}: {
  initial: DateRangeValue
  presets?: DateRangeFilterProps['presets']
}) {
  const [value, setValue] = useState(initial)
  return <DateRangeFilter value={value} onChange={setValue} presets={presets} />
}

export const Empty: Story = {
  args: { value: { since: '', until: '' }, onChange: () => {} },
  render: () => <Controlled initial={{ since: '', until: '' }} />,
}

export const Range: Story = {
  args: { value: { since: '2026-09-01', until: '2026-09-30' }, onChange: () => {} },
  render: () => <Controlled initial={{ since: '2026-09-01', until: '2026-09-30' }} />,
}

export const CustomPresets: Story = {
  args: { value: { since: '', until: '' }, onChange: () => {} },
  render: () => (
    <Controlled
      initial={{ since: '', until: '' }}
      presets={[
        { label: 'Today', days: 0 },
        { label: 'Last 14 days', days: 14 },
        { label: 'Last 180 days', days: 180 },
        { label: 'Everything' },
      ]}
    />
  ),
}

export const Disabled: Story = {
  args: { value: { since: '', until: '' }, onChange: () => {}, disabled: true },
}
