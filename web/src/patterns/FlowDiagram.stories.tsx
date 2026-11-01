import type { Meta, StoryObj } from '@storybook/react-vite'
import { FlowDiagram } from './FlowDiagram'
import { EDGES, LANED_NODES, LANES, NODES, RUN, SPLIT_EDGES, SPLIT_NODES } from './fixtures/flow'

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

export const Lanes: Story = { args: { nodes: LANED_NODES, lanes: LANES } }

export const LanesWithRun: Story = {
  args: { nodes: LANED_NODES, lanes: LANES, statuses: RUN, selectedId: 'ask' },
}

export const LanesAcrossBrackets: Story = {
  args: { nodes: SPLIT_NODES, edges: SPLIT_EDGES, lanes: LANES },
}

export const LanesNarrow: Story = {
  args: { nodes: LANED_NODES, lanes: LANES },
  decorators: Narrow.decorators,
}

export const CollectionNavigation: Story = {
  args: {
    label: 'Collection structure',
    selectedId: 'policy',
    focusSelected: true,
    nodes: [
      {
        id: 'home',
        shape: 'card',
        tone: 'flow',
        glyph: 'collection',
        title: 'Team handbook',
        kindLabel: 'Collection',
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
