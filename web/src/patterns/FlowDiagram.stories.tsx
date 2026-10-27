import type { Meta, StoryObj } from '@storybook/react-vite'
import { FlowDiagram } from './FlowDiagram'
import type { FlowEdgeSpec, FlowNodeSpec, FlowStatus } from './flowLayout'

const NODES: FlowNodeSpec[] = [
  {
    id: 'start',
    shape: 'card',
    tone: 'trigger',
    glyph: 'schedule',
    kindLabel: 'Starts',
    title: 'Runs every 3 hours',
  },
  {
    id: 'read',
    shape: 'card',
    tone: 'agent',
    glyph: 'agent',
    kindLabel: 'Agent',
    title: 'Read',
    detail: 'Read the new comments and mark the real problems',
    openable: true,
  },
  {
    id: 'decide',
    shape: 'pill',
    tone: 'flow',
    glyph: 'decision',
    title: 'Decide?',
    openable: true,
  },
  {
    id: 'ask',
    shape: 'card',
    tone: 'person',
    glyph: 'person',
    kindLabel: 'Person step',
    title: 'Ask',
    detail: 'Waits for lender@example.com',
    openable: true,
  },
  {
    id: 'fan',
    shape: 'group',
    tone: 'flow',
    glyph: 'fork',
    title: 'Fan out',
    detail: 'at the same time',
  },
  {
    id: 'left',
    shape: 'card',
    tone: 'agent',
    glyph: 'agent',
    kindLabel: 'Agent',
    title: 'Summarise',
    detail: 'Summarise the thread',
    parent: 'fan',
    openable: true,
  },
  {
    id: 'right',
    shape: 'card',
    tone: 'action',
    glyph: 'action',
    kindLabel: 'Linear',
    logo: 'Linear',
    title: 'Comment',
    detail: 'linear.create_comment',
    parent: 'fan',
    openable: true,
  },
  {
    id: 'gate',
    shape: 'gate',
    tone: 'person',
    glyph: 'approval',
    kindLabel: 'Approval',
    title: 'Person approves',
    detail: 'before Notify',
    openable: true,
  },
  {
    id: 'notify',
    shape: 'card',
    tone: 'action',
    glyph: 'action',
    kindLabel: 'Slack',
    logo: 'Slack',
    title: 'Notify',
    detail: 'slack.post_message',
    openable: true,
  },
  { id: 'end', shape: 'end', tone: 'flow', glyph: 'end', title: 'End' },
]

const EDGES: FlowEdgeSpec[] = [
  { from: 'start', to: 'read' },
  { from: 'read', to: 'decide' },
  { from: 'decide', to: 'ask', label: 'problem' },
  { from: 'decide', to: 'end', label: 'otherwise' },
  { from: 'ask', to: 'fan' },
  { from: 'fan', to: 'gate' },
  { from: 'gate', to: 'notify' },
]

const RUN: Record<string, FlowStatus> = {
  start: { tone: 'stopped', label: 'Finished', finished: true },
  read: { tone: 'stopped', label: 'Finished', finished: true },
  decide: { tone: 'stopped', label: 'Finished', finished: true },
  ask: { tone: 'failed', label: 'Failed' },
  gate: { tone: 'needs-you', label: 'Needs you' },
}

const meta = {
  title: 'Patterns/FlowDiagram',
  component: FlowDiagram,
  args: { label: 'Workflow diagram', nodes: NODES, edges: EDGES },
} satisfies Meta<typeof FlowDiagram>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = {}

export const WithRun: Story = { args: { statuses: RUN, selectedId: 'ask' } }

export const Narrow: Story = {
  decorators: [
    (Story) => (
      <div style={{ maxWidth: 360 }}>
        <Story />
      </div>
    ),
  ],
}
