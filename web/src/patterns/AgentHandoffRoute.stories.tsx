import type { Meta, StoryObj } from '@storybook/react-vite'
import { AgentHandoffRoute, AgentTrail } from './AgentHandoffRoute'

const meta = {
  title: 'Patterns/AgentHandoffRoute',
  component: AgentHandoffRoute,
  args: {
    from: { id: 'agent-freshness', name: 'Data freshness monitor' },
    to: { id: 'agent-invoices', name: 'Invoice lookup', owner: 'Dana Novak' },
    goal: 'Look up the three overdue invoices behind the stale billing table and list who owns each.',
    note: 'Dana Novak will be able to read this goal. You decide once. After that, these two agents hand work over without asking.',
  },
  decorators: [
    (Story) => (
      <div style={{ maxWidth: 560 }}>
        <Story />
      </div>
    ),
  ],
} satisfies Meta<typeof AgentHandoffRoute>

export default meta
type Story = StoryObj<typeof meta>

export const AnotherOwner: Story = {}

export const BothYours: Story = {
  args: {
    to: { id: 'agent-notes', name: 'Release notes drafter' },
    goal: 'Draft this week’s release notes from the merged changes.',
    note: 'You decide once. After that, these two agents hand work over without asking.',
  },
}

export const Narrow: Story = {
  decorators: [
    (Story) => (
      <div style={{ maxWidth: 320 }}>
        <Story />
      </div>
    ),
  ],
}

export const Trail: Story = {
  render: () => (
    <AgentTrail
      agents={[
        { id: 'agent-freshness', name: 'Data freshness monitor' },
        { id: 'agent-invoices', name: 'Invoice lookup' },
      ]}
      lastState="attention"
    />
  ),
}
