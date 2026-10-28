import type { FlowEdgeSpec, FlowLane, FlowNodeSpec, FlowStatus } from '../flowLayout'

export const NODES: FlowNodeSpec[] = [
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

export const EDGES: FlowEdgeSpec[] = [
  { from: 'start', to: 'read' },
  { from: 'read', to: 'decide' },
  { from: 'decide', to: 'ask', label: 'problem' },
  { from: 'decide', to: 'end', label: 'otherwise' },
  { from: 'ask', to: 'fan' },
  { from: 'fan', to: 'gate' },
  { from: 'gate', to: 'notify' },
]

export const RUN: Record<string, FlowStatus> = {
  start: { tone: 'stopped', label: 'Finished', finished: true },
  read: { tone: 'stopped', label: 'Finished', finished: true },
  decide: { tone: 'stopped', label: 'Finished', finished: true },
  ask: { tone: 'failed', label: 'Failed' },
  gate: { tone: 'needs-you', label: 'Needs you' },
}

export const LANES: FlowLane[] = [
  { id: 'people', label: 'People' },
  { id: 'agents', label: 'Agents' },
  { id: 'checks', label: 'Checks' },
  { id: 'actions', label: 'Actions' },
]

const LANE_OF: Record<string, string> = {
  read: 'agents',
  decide: 'checks',
  ask: 'people',
  left: 'agents',
  right: 'actions',
  gate: 'people',
  notify: 'actions',
}

export const LANED_NODES: FlowNodeSpec[] = NODES.map((node) => ({
  ...node,
  lane: LANE_OF[node.id],
}))

const step = (
  id: string,
  lane: string | undefined,
  extra: Partial<FlowNodeSpec> = {},
): FlowNodeSpec => ({
  id,
  shape: 'card',
  tone: 'agent',
  glyph: 'agent',
  title: id,
  lane,
  ...extra,
})

export const SPLIT_NODES: FlowNodeSpec[] = [
  step('start', 'people', { tone: 'trigger', glyph: 'start' }),
  step('plan', 'agents'),
  step('split', undefined, {
    shape: 'group',
    tone: 'flow',
    glyph: 'fork',
    detail: 'at the same time',
  }),
  step('ask-owner', 'people', { parent: 'split', tone: 'person', glyph: 'person' }),
  step('check-risk', 'checks', { parent: 'split', shape: 'pill', tone: 'flow', glyph: 'decision' }),
  step('notify-team', 'actions', { parent: 'split', tone: 'action', glyph: 'action' }),
  step('retry', undefined, {
    shape: 'group',
    tone: 'flow',
    glyph: 'repeat',
    detail: 'repeat up to 3 times',
  }),
  step('draft', 'agents', { parent: 'retry' }),
  step('publish', 'actions', { parent: 'retry', tone: 'action', glyph: 'action' }),
  step('stop', undefined, { shape: 'end', tone: 'flow', glyph: 'end' }),
]

export const SPLIT_EDGES: FlowEdgeSpec[] = [
  { from: 'start', to: 'plan' },
  { from: 'plan', to: 'split' },
  { from: 'split', to: 'retry' },
  { from: 'draft', to: 'publish', label: 'approved' },
  { from: 'retry', to: 'stop', label: 'when done' },
]
