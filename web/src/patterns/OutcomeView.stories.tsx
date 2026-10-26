import { Button } from '@keboola/design'
import type { Meta, StoryObj } from '@storybook/react-vite'
import { AgentAvatar } from './AgentAvatar'
import { OutcomeView } from './OutcomeView'

const meta = {
  title: 'Patterns/OutcomeView',
  component: OutcomeView,
  parameters: { layout: 'padded' },
  args: {
    mark: <AgentAvatar seed="deal-hygiene" size={64} />,
    title: 'Tomas Berg shared Deal hygiene check with you',
    description: 'You can use it as a member of Sales Ops · 2 days ago',
    actions: <Button size="small">Start a conversation</Button>,
  },
} satisfies Meta<typeof OutcomeView>

export default meta
type Story = StoryObj<typeof meta>

export const SharedWithYou: Story = {}

export const Declined: Story = {
  args: {
    mark: <AgentAvatar seed="expense" size={64} state="attention" />,
    title: 'Admin declined sharing with Everyone',
    description: 'Expense policy helper · 3 days ago',
    children: (
      <blockquote style={{ margin: 0 }}>
        Share it with Finance first, then we can widen it.
      </blockquote>
    ),
    actions: (
      <>
        <Button size="small">Change sharing…</Button>
        <Button size="small" variant="secondary">
          Dismiss
        </Button>
      </>
    ),
    footnote: 'You asked to share this agent',
  },
}

export const ArtifactWithCover: Story = {
  args: {
    markShape: 'thumb',
    mark: (
      <img
        className="outcome-view__thumb"
        alt=""
        src="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='1200' height='630'%3E%3Crect width='1200' height='630' fill='%23dfe9f5'/%3E%3Crect x='80' y='80' width='520' height='60' rx='12' fill='%2390a8c8'/%3E%3Crect x='80' y='200' width='1040' height='340' rx='16' fill='%23ffffff'/%3E%3C/svg%3E"
      />
    ),
    title: 'Jana Nováková shared Q3 revenue plan with you',
    description: 'You can edit · updated Oct 7',
    children: (
      <p className="outcome-view__summary">Revenue by region with the forecast for next quarter.</p>
    ),
    actions: (
      <>
        <Button size="small">Open</Button>
        <Button size="small" variant="secondary">
          View details
        </Button>
      </>
    ),
  },
}
