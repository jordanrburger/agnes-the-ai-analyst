import type { Meta, StoryObj } from '@storybook/react-vite'
import { useState } from 'react'
import { KpiTiles } from './KpiCharts'
import { TimeRange, type TimeRangeOption } from './TimeRange'

const meta = {
  title: 'Patterns/TimeRange',
  component: TimeRange,
} satisfies Meta<typeof TimeRange>

export default meta
type Story = StoryObj<typeof meta>

const WINDOWS: TimeRangeOption<string>[] = [
  { value: '24h', label: '24h', title: 'Last 24 hours' },
  { value: '7d', label: '7d', title: 'Last 7 days' },
  { value: '30d', label: '30d', title: 'Last 30 days' },
]

function Controlled({ initial }: { initial: string }) {
  const [value, setValue] = useState(initial)
  return <TimeRange value={value} options={WINDOWS} onChange={setValue} />
}

export const Default: Story = {
  args: { value: '7d', options: WINDOWS, onChange: () => {} },
  render: () => <Controlled initial="7d" />,
}

export const Disabled: Story = {
  args: { value: '30d', options: WINDOWS, onChange: () => {}, disabled: true },
}

function WithTiles() {
  const [value, setValue] = useState('7d')
  const scale = value === '24h' ? 1 : value === '7d' ? 7 : 30
  return (
    <div style={{ display: 'grid', gap: 12 }}>
      <div style={{ display: 'flex', justifyContent: 'flex-end' }}>
        <TimeRange value={value} options={WINDOWS} onChange={setValue} />
      </div>
      <KpiTiles
        label="Adoption in the selected window"
        columns={3}
        tiles={[
          { label: 'Active users', value: String(12 * scale) },
          { label: 'Sessions', value: String(40 * scale) },
          { label: 'Queries', value: String(310 * scale) },
        ]}
      />
    </div>
  )
}

export const InSectionActions: Story = {
  args: { value: '7d', options: WINDOWS, onChange: () => {} },
  render: () => <WithTiles />,
}
