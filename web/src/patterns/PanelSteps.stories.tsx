import type { Meta, StoryObj } from '@storybook/react-vite'
import { PanelSteps } from './PanelSteps'

const meta = {
  title: 'Patterns/PanelSteps',
  component: PanelSteps,
  args: {
    label: 'Setup progress',
    steps: ['Connect', 'Choose tools', 'Who can use it', 'Done'],
    current: 1,
  },
} satisfies Meta<typeof PanelSteps>

export default meta
type Story = StoryObj<typeof meta>

export const InProgress: Story = {}

export const FirstStep: Story = {
  args: { current: 0 },
}

export const Finished: Story = {
  args: { current: 4 },
}
