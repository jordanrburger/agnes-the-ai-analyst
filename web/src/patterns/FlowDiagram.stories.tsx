import type { Meta, StoryObj } from '@storybook/react-vite'
import { fn } from 'storybook/test'
import { FlowDiagram } from './FlowDiagram'
import {
  DECISION_EDGES,
  DECISION_NODES,
  EDGES,
  EDIT_EDGES,
  EDIT_NODES,
  EDIT_PROBLEMS,
  LANED_NODES,
  LANES,
  LONG_EDGES,
  LONG_NODES,
  LONG_RUN,
  LONG_TEXT_EDGES,
  LONG_TEXT_NODES,
  NODES,
  ROW_EDGES,
  ROW_LANES,
  ROW_NODES,
  RUN,
} from './fixtures/flow'
import type { FlowStatus } from './flowLayout'

const WAITING_RUN: Record<string, FlowStatus> = {
  ...RUN,
  ask: { tone: 'waiting', label: 'Waiting for Bo Lindqvist' },
  gate: { tone: 'stopped', label: 'Finished', finished: true },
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

export const SelectedCard: Story = {
  args: {
    statuses: RUN,
    selectedId: 'read',
    onOpen: fn(),
    onBackgroundClick: fn(),
    selectedCard: {
      label: 'Read details',
      onClose: fn(),
      render: () => (
        <div style={{ padding: 16, display: 'grid', gap: 12 }}>
          <p style={{ margin: 0 }}>Read the new comments and mark the real problems.</p>
          <button type="button">Open run</button>
        </div>
      ),
    },
  },
}

export const Narrow: Story = {
  decorators: [
    (Story) => (
      <div style={{ maxWidth: 360 }}>
        <Story />
      </div>
    ),
  ],
}

export const Lanes: Story = { args: { nodes: LANED_NODES, lanes: LANES, wrap: true } }

export const LaneRows: Story = {
  args: {
    nodes: ROW_NODES,
    edges: ROW_EDGES,
    lanes: ROW_LANES,
    laneRows: true,
    compact: true,
    statuses: RUN,
    selectedId: 'ask',
  },
}

export const CompactRun: Story = {
  args: { nodes: LANED_NODES, lanes: LANES, wrap: true, compact: true, statuses: RUN },
}

export const CompactRunWaitingForSomeoneElse: Story = {
  args: { nodes: LANED_NODES, lanes: LANES, wrap: true, compact: true, statuses: WAITING_RUN },
}

export const LanesWithRun: Story = {
  args: { nodes: LANED_NODES, lanes: LANES, wrap: true, statuses: RUN, selectedId: 'ask' },
}

export const Wrapped: Story = {
  args: { nodes: LONG_NODES, edges: LONG_EDGES, lanes: LANES, wrap: true },
}

export const Stacked: Story = {
  args: { nodes: LANED_NODES, lanes: LANES, wrap: true, stack: true },
}

export const WrappedWithRun: Story = {
  args: {
    nodes: LONG_NODES,
    edges: LONG_EDGES,
    lanes: LANES,
    wrap: true,
    statuses: LONG_RUN,
    selectedId: 's6',
  },
}

export const LongText: Story = {
  args: {
    nodes: LONG_TEXT_NODES,
    edges: LONG_TEXT_EDGES,
    lanes: LANES,
    wrap: true,
    onOpen: fn(),
    cardMenu: () => [{ label: 'Delete', danger: true, onSelect: picked }],
  },
}

export const WrappedDecision: Story = {
  args: { nodes: DECISION_NODES, edges: DECISION_EDGES, lanes: LANES, wrap: true },
  decorators: [
    (Story) => (
      <div style={{ maxWidth: 760 }}>
        <Story />
      </div>
    ),
  ],
}

export const WrappedNarrow: Story = {
  args: { nodes: LONG_NODES, edges: LONG_EDGES, lanes: LANES, wrap: true },
  decorators: Narrow.decorators,
}

const STEPS = new Set(['read', 'decide', 'ask', 'fan', 'left', 'right', 'notify'])
const picked = fn()
const DROPS = [
  'add-start',
  'add-read',
  'add-problem',
  'add-ask',
  'add-decide',
  'add-fan',
  'add-notify',
]
const around = (id: string) =>
  new Set(
    EDIT_EDGES.filter((edge) => edge.from === id || edge.to === id).flatMap((edge) => [
      edge.insert?.id,
      edge.to,
    ]),
  )

export const Editable: Story = {
  args: {
    nodes: EDIT_NODES,
    edges: EDIT_EDGES,
    lanes: LANES,
    wrap: true,
    selectedId: 'fan',
    onOpen: fn(),
    problems: EDIT_PROBLEMS,
    insertMenu: () => [
      { label: 'Agent', onSelect: picked },
      { label: 'Person step', onSelect: picked },
      { label: 'Action', onSelect: picked },
      { label: 'Decision', onSelect: picked },
    ],
    cardMenu: (id) =>
      STEPS.has(id)
        ? [
            {
              label: 'Move earlier',
              disabled: id === 'read',
              disabledReason: 'It is already the first step',
              onSelect: picked,
            },
            { label: 'Move later', onSelect: picked },
            { label: 'Move to…', onSelect: picked },
            { label: 'Delete', danger: true, onSelect: picked },
          ]
        : [],
    moveTargets: (id) => (STEPS.has(id) ? DROPS.filter((drop) => !around(id).has(drop)) : []),
    onMove: fn(),
  },
}

export const Highlighted: Story = {
  args: {
    nodes: EDIT_NODES,
    edges: EDIT_EDGES,
    lanes: LANES,
    wrap: true,
    onOpen: fn(),
    highlighted: new Set(['ask', 'notify']),
  },
}

export const HighlightedConnector: Story = {
  args: {
    nodes: EDIT_NODES,
    edges: EDIT_EDGES,
    lanes: LANES,
    wrap: true,
    onOpen: fn(),
    highlightedEdges: new Set([1]),
  },
}

export const SpaceNavigation: Story = {
  args: {
    label: 'Space structure',
    selectedId: 'policy',
    focusSelected: true,
    nodes: [
      {
        id: 'home',
        shape: 'card',
        tone: 'flow',
        glyph: 'space',
        title: 'Team handbook',
        kindLabel: 'Space',
        detail: 'Owner',
        href: '#home',
      },
      {
        id: 'policy',
        shape: 'card',
        tone: 'flow',
        glyph: 'artifact',
        title: 'Travel policy',
        kindLabel: 'Artifact',
        detail: 'Reader · You are here',
        href: '#policy',
      },
      {
        id: 'page',
        shape: 'card',
        tone: 'flow',
        glyph: 'page',
        title: 'Expenses',
        kindLabel: 'Page',
        detail: 'Reader',
        href: '#page',
      },
      {
        id: 'locked',
        shape: 'card',
        tone: 'flow',
        glyph: 'locked',
        title: 'Partner agreement',
        kindLabel: 'Artifact',
        detail: 'Request access',
        href: '#access',
      },
    ],
    edges: [
      { from: 'home', to: 'policy' },
      { from: 'policy', to: 'page' },
      { from: 'home', to: 'locked' },
      { from: 'page', to: 'policy', label: 'Link', reference: true },
    ],
  },
}
