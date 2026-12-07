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
    note: 'Approved by: Reviewer agent',
    noteTarget: 'right~approval',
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
  { id: 'people', label: 'People', color: 'violet', glyph: 'person' },
  { id: 'agents', label: 'Agents', color: 'navy', glyph: 'agent' },
  { id: 'checks', label: 'Checks', color: 'amber', glyph: 'decision' },
  { id: 'actions', label: 'Actions', color: 'slate', glyph: 'action' },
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
  laned('read'),
  laned('decide'),
  laned('ask'),
  plus('add-ask', 'Add a step after “Ask”'),
  laned('fan', { openable: true }),
  laned('left'),
  laned('right'),
  laned('gate'),
  laned('notify'),
  plus('add-notify', 'Add a step after “Notify”'),
  laned('end'),
]

const at = (id: string, label: string) => ({ insert: { id, label } })

export const EDIT_EDGES: FlowEdgeSpec[] = [
  { from: 'start', to: 'read', ...at('add-start', 'Add a step at the start') },
  { from: 'read', to: 'decide', ...at('add-read', 'Add a step after “Read”') },
  {
    from: 'decide',
    to: 'ask',
    label: 'problem',
    ...at('add-problem', 'Add a step at the start of “problem” in “Decide”'),
  },
  { from: 'decide', to: 'end', label: 'otherwise' },
  { from: 'ask', to: 'add-ask' },
  { from: 'add-ask', to: 'fan', ...at('add-decide', 'Add a step after “Decide”') },
  { from: 'fan', to: 'gate', ...at('add-fan', 'Add a step after “Fan out”') },
  { from: 'gate', to: 'notify' },
  { from: 'notify', to: 'add-notify' },
]

export const EDIT_PROBLEMS: Record<string, FlowProblem> = {
  notify: { count: 2, label: '2 problems' },
}

const LONG_STEPS: [string, string, Partial<FlowNodeSpec>][] = [
  ['Skip repeats', 'checks', { tone: 'flow', glyph: 'check', kindLabel: 'Check' }],
  ['Read the ticket', 'agents', { kindLabel: 'Agent' }],
  ['Rate severity', 'agents', { kindLabel: 'Agent' }],
  ['Confirm it is urgent', 'people', { tone: 'person', glyph: 'person', kindLabel: 'Person step' }],
  ['Look up the account', 'agents', { kindLabel: 'Agent' }],
  ['Find similar tickets', 'agents', { kindLabel: 'Agent' }],
  ['Draft the reply', 'agents', { kindLabel: 'Agent' }],
  [
    'Approve the reply',
    'people',
    { shape: 'gate', tone: 'person', glyph: 'approval', kindLabel: 'Approval' },
  ],
  ['Post the reply', 'actions', { tone: 'action', glyph: 'action', kindLabel: 'Linear' }],
  ['Tell the owners', 'actions', { tone: 'action', glyph: 'message', kindLabel: 'Slack' }],
]

export const LONG_NODES: FlowNodeSpec[] = [
  {
    id: 'start',
    shape: 'card',
    tone: 'trigger',
    glyph: 'schedule',
    kindLabel: 'Starts',
    title: 'Every hour',
  },
  ...LONG_STEPS.map(([title, lane, extra], index) => ({
    id: `s${index}`,
    shape: 'card' as const,
    tone: 'agent' as const,
    glyph: 'agent' as const,
    title,
    lane,
    ...extra,
  })),
]

export const LONG_EDGES: FlowEdgeSpec[] = LONG_NODES.slice(1).map((node, index) => ({
  from: (LONG_NODES[index] as FlowNodeSpec).id,
  to: node.id,
}))

export const LONG_RUN: Record<string, FlowStatus> = {
  start: { tone: 'stopped', label: 'Finished', finished: true },
  s0: { tone: 'stopped', label: 'Finished', finished: true },
  s1: { tone: 'stopped', label: 'Finished', finished: true },
  s2: { tone: 'stopped', label: 'Finished', finished: true },
  s3: { tone: 'stopped', label: 'Finished', finished: true },
  s4: { tone: 'stopped', label: 'Finished', finished: true },
  s5: { tone: 'stopped', label: 'Finished', finished: true },
  s6: { tone: 'running', label: 'Running' },
}

const query = (id: string, extra: Partial<FlowNodeSpec>): FlowNodeSpec => ({
  id,
  shape: 'card',
  tone: 'action',
  glyph: 'database',
  kindLabel: 'Shared data',
  title: 'Compare cloud costs with last week',
  detail: 'Run a fixed query',
  lane: 'actions',
  openable: true,
  ...extra,
})

export const LONG_TEXT_NODES: FlowNodeSpec[] = [
  query('fits', {}),
  query('long-kind', {
    glyph: 'app',
    kindLabel: 'Shared data app job',
    title: 'Compare cloud costs with last week across every region and every team',
    detail: 'Run a fixed query against the finance warehouse every Monday morning',
  }),
  query('one-word', { title: 'Comparecloudcostswithlastweekacrosseveryregionandteam' }),
]

export const LONG_TEXT_EDGES: FlowEdgeSpec[] = [
  { from: 'fits', to: 'long-kind' },
  { from: 'long-kind', to: 'one-word' },
]

export const DECISION_NODES: FlowNodeSpec[] = [
  {
    id: 'start',
    shape: 'card',
    tone: 'trigger',
    glyph: 'schedule',
    kindLabel: 'Starts',
    title: 'Every Monday',
  },
  query('read', { title: 'Read open invoices', lane: 'actions' }),
  {
    id: 'judge',
    shape: 'card',
    tone: 'agent',
    glyph: 'agent',
    kindLabel: 'Agent',
    title: 'Rate each account',
    lane: 'agents',
  },
  {
    id: 'route',
    shape: 'pill',
    tone: 'flow',
    glyph: 'decision',
    title: 'How many open invoices?',
    lane: 'checks',
  },
  {
    id: 'many',
    shape: 'card',
    tone: 'person',
    glyph: 'person',
    kindLabel: 'Person step',
    title: 'Call the account owner',
    lane: 'people',
  },
  {
    id: 'few',
    shape: 'card',
    tone: 'action',
    glyph: 'message',
    kindLabel: 'Slack',
    title: 'Post a reminder',
    lane: 'actions',
  },
  { id: 'end', shape: 'end', tone: 'flow', glyph: 'end', title: 'End' },
]

export const DECISION_EDGES: FlowEdgeSpec[] = [
  { from: 'start', to: 'read' },
  { from: 'read', to: 'judge' },
  { from: 'judge', to: 'route' },
  { from: 'route', to: 'many', label: 'Account: open invoice count is more than 10' },
  { from: 'route', to: 'few', label: 'Account: open invoice count is less than 10' },
  { from: 'route', to: 'end', label: 'otherwise' },
]

export const ROW_LANES: FlowLane[] = [
  {
    id: 'agnes',
    label: 'Built in',
    subtitle: 'Data, checks, artifacts',
    color: 'slate',
    glyph: 'action',
  },
  { id: 'agent:reviewer', label: 'Reviewer', subtitle: 'Agent', avatar: 'reviewer' },
  {
    id: 'person:lender',
    label: 'lender@example.com',
    subtitle: 'Approver',
    color: 'violet',
    glyph: 'person',
  },
  {
    id: 'connection:slack',
    label: 'Slack',
    subtitle: 'Connection',
    color: 'cobalt',
    glyph: 'plug',
  },
]

const ROW_LANE_OF: Record<string, string> = {
  start: 'agnes',
  read: 'agent:reviewer',
  ask: 'person:lender',
  notify: 'connection:slack',
}

export const ROW_NODES: FlowNodeSpec[] = NODES.filter((node) => ROW_LANE_OF[node.id]).map(
  (node) => ({ ...node, lane: ROW_LANE_OF[node.id] }),
)

export const ROW_EDGES: FlowEdgeSpec[] = [
  { from: 'start', to: 'read' },
  { from: 'read', to: 'ask' },
  { from: 'ask', to: 'notify' },
]
