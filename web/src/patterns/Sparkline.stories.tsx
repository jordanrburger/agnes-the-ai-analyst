import type { Meta, StoryObj } from '@storybook/react-vite'
import { Sparkline } from './Sparkline'

const meta = {
  title: 'Patterns/Sparkline',
  component: Sparkline,
  args: { values: [380, 392, 401, 398, 420, 431, 425, 448] },
  decorators: [
    (Story) => (
      <div style={{ width: 240, height: 36 }}>
        <Story />
      </div>
    ),
  ],
} satisfies Meta<typeof Sparkline>

export default meta
type Story = StoryObj<typeof meta>

export const Accent: Story = {}

export const Good: Story = { args: { tone: 'good' } }

export const Bad: Story = { args: { tone: 'bad', values: [448, 431, 425, 420, 401, 392, 380] } }

export const Neutral: Story = { args: { tone: 'neutral' } }

export const TooShort: Story = { args: { values: [42] } }
