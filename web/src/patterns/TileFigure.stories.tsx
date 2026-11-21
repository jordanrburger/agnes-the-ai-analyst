import type { Meta, StoryObj } from '@storybook/react-vite'
import { TileFigure } from './TileFigure'

const months = [
  '2026-04',
  '2026-05',
  '2026-06',
  '2026-07',
  '2026-08',
  '2026-09',
  '2026-10',
  '2026-11',
]

const meta = {
  title: 'Patterns/TileFigure',
  component: TileFigure,
  decorators: [
    (Story) => (
      <div style={{ width: 240, padding: 16 }}>
        <Story />
      </div>
    ),
  ],
  args: {
    data: { shape: 'trend', values: [3.1, 3.4, 3.2, 3.6, 3.5, 3.9] },
  },
} satisfies Meta<typeof TileFigure>

export default meta
type Story = StoryObj<typeof meta>

export const Trend: Story = {}

export const Goal: Story = {
  args: {
    data: {
      shape: 'goal',
      values: [1.52, 1.56, 1.6, 1.69, 1.74],
      target: 1.79,
      good: 'up',
      goalText: '98% of $1.79M goal',
    },
  },
}

export const Rate: Story = {
  args: { data: { shape: 'rate', values: [109, 110.5, 111, 112.2, 112.8, 112.6, 112.4, 112] } },
}

export const LowerIsBetter: Story = {
  args: {
    data: { shape: 'lower', values: [5.1, 4.8, 4.2, 4.4, 4.0, 3.6], target: 4, good: 'down' },
  },
}

export const Count: Story = {
  args: { data: { shape: 'count', values: [71, 78, 74, 80, 84, 87] } },
}

export const FlaggedCount: Story = {
  args: {
    alert: true,
    wide: true,
    data: { shape: 'count', values: [1, 2, 1, 2, 1, 2, 2, 4], periods: months },
  },
}
