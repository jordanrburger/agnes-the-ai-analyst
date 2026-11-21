import type { Meta, StoryObj } from '@storybook/react-vite'
import { RangeChart } from './RangeChart'

const months = ['2026-06', '2026-07', '2026-08', '2026-09', '2026-10', '2026-11']
const series = (values: number[]) => values.map((value, i) => ({ period: months[i]!, value }))
const money = (value: number) => `$${Math.round(value / 1000)}k`

const meta = {
  title: 'Patterns/RangeChart',
  component: RangeChart,
  args: {
    label: 'Churned accounts',
    series: series([3, 2, 3, 2, 3, 4]),
    format: (value: number) => String(value),
  },
} satisfies Meta<typeof RangeChart>

export default meta
type Story = StoryObj<typeof meta>

export const OutsideItsRange: Story = { args: { alert: true } }

export const WithTarget: Story = {
  args: {
    label: 'Monthly recurring revenue',
    series: series([1468000, 1512000, 1559000, 1601000, 1688000, 1742000]),
    target: 1786000,
    format: money,
  },
}
