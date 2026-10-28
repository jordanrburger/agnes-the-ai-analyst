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
