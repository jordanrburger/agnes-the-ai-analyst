import type { Meta, StoryObj } from '@storybook/react-vite'
import { MetricCard, MetricCardGrid } from './MetricCard'

const meta = {
  title: 'Patterns/MetricCard',
  component: MetricCard,
  args: {
    label: 'Active users',
    value: '1,284',
    delta: { movement: 'up', tone: 'good', text: '8.1% vs last week', short: '+8.1%' },
    spark: [980, 1010, 1102, 1090, 1150, 1210, 1284],
    href: '#',
    foot: 'Adoption · last 7 days',
  },
} satisfies Meta<typeof MetricCard>

export default meta
type Story = StoryObj<typeof meta>

export const Linked: Story = {}

export const Plain: Story = {
  args: { href: undefined, delta: undefined, spark: undefined, foot: 'distinct people' },
}

export const Current: Story = { args: { current: true } }

export const WithInfo: Story = {
  args: {
    href: undefined,
    info: 'People who sent at least one message in the last 7 days, counted once each.',
  },
}

export const Grid: Story = {
  render: (args) => (
    <MetricCardGrid label="Adoption" columns={3}>
      <MetricCard {...args} />
      <MetricCard
        {...args}
        label="Sessions"
        value="7,921"
        delta={{ movement: 'down', tone: 'bad', text: '3.2% vs last week', short: '−3.2%' }}
      />
      <MetricCard {...args} label="Cost" value="$412" delta={undefined} spark={undefined} />
    </MetricCardGrid>
  ),
}
