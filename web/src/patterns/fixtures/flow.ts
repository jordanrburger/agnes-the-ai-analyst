import type { FlowEdgeSpec, FlowLane, FlowNodeSpec, FlowProblem, FlowStatus } from '../flowLayout'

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

const plus = (id: string, title: string): FlowNodeSpec => ({
  id,
  shape: 'slot',
  tone: 'flow',
  glyph: 'add',
  title,
})

const laned = (id: string, extra: Partial<FlowNodeSpec> = {}): FlowNodeSpec => ({
  ...(LANED_NODES.find((node) => node.id === id) as FlowNodeSpec),
  ...extra,
})

export const EDIT_NODES: FlowNodeSpec[] = [
  laned('start', { openable: true }),
  plus('add-start', 'Add a step at the start'),
  laned('read'),
  plus('add-read', 'Add a step after “Read”'),
  laned('decide'),
  plus('add-problem', 'Add a step at the start of “problem” in “Decide”'),
  laned('ask'),
  plus('add-ask', 'Add a step after “Ask”'),
  plus('add-decide', 'Add a step after “Decide”'),
  laned('fan', { openable: true }),
  laned('left'),
  laned('right'),
  plus('add-fan', 'Add a step after “Fan out”'),
  laned('gate'),
  laned('notify'),
  plus('add-notify', 'Add a step after “Notify”'),
  laned('end'),
]

export const EDIT_EDGES: FlowEdgeSpec[] = [
  { from: 'start', to: 'add-start' },
  { from: 'add-start', to: 'read' },
  { from: 'read', to: 'add-read' },
  { from: 'add-read', to: 'decide' },
  { from: 'decide', to: 'add-problem', label: 'problem' },
  { from: 'decide', to: 'end', label: 'otherwise' },
  { from: 'add-problem', to: 'ask' },
  { from: 'ask', to: 'add-ask' },
  { from: 'add-ask', to: 'add-decide' },
  { from: 'add-decide', to: 'fan' },
  { from: 'fan', to: 'add-fan' },
  { from: 'add-fan', to: 'gate' },
  { from: 'gate', to: 'notify' },
  { from: 'notify', to: 'add-notify' },
]

export const EDIT_PROBLEMS: Record<string, FlowProblem> = {
  notify: { count: 2, label: '2 problems' },
}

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

export const NESTED_NODES: FlowNodeSpec[] = [
  step('start', 'people', { tone: 'trigger', glyph: 'start' }),
  step('outer', undefined, {
    shape: 'group',
    tone: 'flow',
    glyph: 'fork',
    detail: 'at the same time',
  }),
  step('inner', undefined, {
    shape: 'group',
    tone: 'flow',
    glyph: 'repeat',
    detail: 'repeat up to 2 times',
    parent: 'outer',
  }),
  step('work', 'agents', { parent: 'inner' }),
  step('after', 'actions', { tone: 'action', glyph: 'action' }),
]

export const NESTED_EDGES: FlowEdgeSpec[] = [
  { from: 'start', to: 'outer' },
  { from: 'outer', to: 'after' },
]

export const SIBLING_NODES: FlowNodeSpec[] = [
  step('src', 'agents'),
  step('g', undefined, { shape: 'group', tone: 'flow', glyph: 'fork' }),
  step('a', 'agents', { parent: 'g' }),
  step('b', 'agents', { parent: 'g' }),
  step('h', undefined, { shape: 'group', tone: 'flow', glyph: 'fork' }),
  step('c', 'agents', { parent: 'h' }),
  step('out', 'actions', { tone: 'action', glyph: 'action' }),
]

export const SIBLING_EDGES: FlowEdgeSpec[] = [
  { from: 'src', to: 'g' },
  { from: 'src', to: 'h' },
  { from: 'a', to: 'b' },
  { from: 'g', to: 'out' },
  { from: 'h', to: 'out' },
]

export const PARALLEL_NODES: FlowNodeSpec[] = [step('p', 'agents'), step('q', 'checks')]

export const PARALLEL_EDGES: FlowEdgeSpec[] = [
  { from: 'p', to: 'q', label: 'yes' },
  { from: 'p', to: 'q', label: 'no' },
]

export const CYCLE_NODES: FlowNodeSpec[] = [
  step('x', 'people'),
  step('g', undefined, { shape: 'group', tone: 'flow', glyph: 'repeat' }),
  step('a', 'agents', { parent: 'g' }),
  step('b', 'actions', { parent: 'g', tone: 'action', glyph: 'action' }),
  step('y', 'checks'),
]

export const CYCLE_EDGES: FlowEdgeSpec[] = [
  { from: 'x', to: 'g' },
  { from: 'g', to: 'y' },
  { from: 'a', to: 'b' },
  { from: 'b', to: 'a', label: 'again' },
]

const CASE_LANES = ['people', 'agents', 'checks', 'actions', 'agents', 'actions']

export const SWITCH_NODES: FlowNodeSpec[] = [
  step('sw', 'checks', { shape: 'pill', tone: 'flow', glyph: 'decision' }),
  ...CASE_LANES.map((lane, i) => step(`case-${i + 1}`, lane)),
]

export const SWITCH_EDGES: FlowEdgeSpec[] = CASE_LANES.map((_, i) => ({
  from: 'sw',
  to: `case-${i + 1}`,
  label: `When the priority is ${i + 1}`,
}))

export const FANOUT_NODES: FlowNodeSpec[] = [
  step('g', undefined, { shape: 'group', tone: 'flow', glyph: 'fork' }),
  step('a', 'agents', { parent: 'g' }),
  step('b', 'actions', { tone: 'action', glyph: 'action' }),
  step('c', 'people', { tone: 'person', glyph: 'person' }),
]

export const FANOUT_EDGES: FlowEdgeSpec[] = [
  { from: 'g', to: 'b', label: 'yes' },
  { from: 'g', to: 'c', label: 'no' },
]

export const TERMINAL_FORK_NODES: FlowNodeSpec[] = [
  step('start', 'people', { shape: 'pill', tone: 'flow', glyph: 'decision' }),
  step('ask', 'people', { tone: 'person', glyph: 'person' }),
  step('route', 'checks', { shape: 'pill', tone: 'flow', glyph: 'decision' }),
  step('both', undefined, { shape: 'group', tone: 'flow', glyph: 'fork' }),
  step('invoices', 'actions', { parent: 'both', tone: 'action', glyph: 'action' }),
  step('customers', 'actions', { parent: 'both', tone: 'action', glyph: 'action' }),
  step('end', undefined, { shape: 'end', tone: 'flow', glyph: 'end' }),
]

export const TERMINAL_FORK_EDGES: FlowEdgeSpec[] = [
  { from: 'start', to: 'ask' },
  { from: 'ask', to: 'route' },
  { from: 'route', to: 'end', label: 'otherwise' },
  { from: 'route', to: 'both', label: 'Ask: verdict is yes' },
]
