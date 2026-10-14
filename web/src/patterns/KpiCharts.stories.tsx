import type { Meta, StoryObj } from '@storybook/react-vite'
import { expect, within } from 'storybook/test'
import { Chart, ChartTile, KpiTiles } from './KpiCharts'

const days = ['Oct 6', 'Oct 7', 'Oct 8', 'Oct 9', 'Oct 10', 'Oct 11', 'Oct 12'].map((label, i) => ({
  label,
  sessions: [3, 5, 0, 4, 6, 1, 2][i],
  prompts: [12, 20, 0, 9, 31, 4, 7][i],
}))

const meta = {
  title: 'Patterns/KpiCharts',
  component: KpiTiles,
  args: {
    label: 'Your activity',
    tiles: [
      { label: 'Active days', value: '5', footnote: 'of the last 7' },
      { label: 'Sessions', value: '21', trend: { direction: 'up', text: '+4 vs last week' } },
      { label: 'Tools explored', value: '9' },
      { label: 'Prompts per session', value: '3.9' },
    ],
  },
} satisfies Meta<typeof KpiTiles>

export default meta
type Story = StoryObj<typeof meta>

export const Tiles: Story = {}

export const QuickFilters: Story = {
  args: {
    label: 'Telemetry',
    tiles: [
      { label: 'Events', value: '1,204', footnote: 'show all', href: '?', current: true },
      { label: 'Errors', value: '17', footnote: 'only failed calls', href: '?only_errors=1' },
      { label: 'Users', value: '42', footnote: 'group by user', href: '?group=user' },
      { label: 'Tools', value: '9', footnote: 'group by tool', href: '?group=tool' },
    ],
  },
  play: async ({ canvasElement }) => {
    const errors = within(canvasElement).getByRole('link', { name: /Errors/ })
    await expect(errors).not.toHaveAttribute('aria-current')
    await expect(within(canvasElement).getByRole('link', { name: /Events/ })).toHaveAttribute(
      'aria-current',
      'true',
    )
  },
}

export const Dashboard: Story = {
  render: (args) => (
    <div style={{ display: 'grid', gap: 16 }}>
      <KpiTiles {...args} />
      <ChartTile
        title="Daily rhythm"
        description="Sessions and prompts per day"
        kind="bar"
        data={days}
        xKey="label"
        series={[
          { dataKey: 'sessions', name: 'Sessions' },
          { dataKey: 'prompts', name: 'Prompts' },
        ]}
        empty="No sessions in this period."
      />
      <ChartTile
        title="Prompts"
        kind="area"
        data={days}
        xKey="label"
        series={[{ dataKey: 'prompts', name: 'Prompts' }]}
        empty="No prompts in this period."
      />
    </div>
  ),
}

export const EmptyChart: Story = {
  render: () => (
    <ChartTile
      title="Daily rhythm"
      kind="bar"
      data={[]}
      xKey="label"
      series={[{ dataKey: 'sessions' }]}
      empty="No sessions in this period."
    />
  ),
}

export const ChartInSection: Story = {
  render: () => (
    <Chart
      kind="line"
      data={days}
      xKey="label"
      series={[{ dataKey: 'sessions', name: 'Sessions' }]}
      empty="No sessions in this period."
    />
  ),
}
