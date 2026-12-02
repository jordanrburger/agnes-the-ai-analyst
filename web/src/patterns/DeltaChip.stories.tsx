import type { Meta, StoryObj } from '@storybook/react-vite'
import { DeltaChip } from './DeltaChip'

const meta = {
  title: 'Patterns/DeltaChip',
  component: DeltaChip,
  args: { movement: 'up', tone: 'good', text: '12.4% vs last quarter', short: '+12.4%' },
} satisfies Meta<typeof DeltaChip>

export default meta
type Story = StoryObj<typeof meta>

export const Good: Story = {}

export const Bad: Story = {
  args: { movement: 'down', tone: 'bad', text: '5.6% vs previous period', short: '−5.6%' },
}

export const Neutral: Story = {
  args: { movement: 'up', tone: 'neutral', text: '2.0% vs previous period', short: '+2.0%' },
}

export const FullSentence: Story = {
  args: { movement: 'flat', tone: 'neutral', text: 'Same as last week', short: undefined },
}

export const IconOnly: Story = {
  args: {
    movement: 'down',
    tone: 'bad',
    text: 'worse than last run',
    short: undefined,
    iconOnly: true,
  },
}
