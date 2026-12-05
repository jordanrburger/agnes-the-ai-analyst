import type { Meta, StoryObj } from '@storybook/react-vite'
import { SplitView } from './SplitView'
import { StateView } from './StateView'

const list = (
  <div style={{ padding: 16, display: 'grid', gap: 8 }}>
    {['Research Analyst', 'Market Monitor', 'Meeting Notes'].map((name, i) => (
      <div
        key={name}
        style={{
          padding: 10,
          borderRadius: 'var(--ds-radius-card)',
          background: i === 0 ? 'var(--ds-state-selected-bg)' : undefined,
        }}
      >
        {name}
      </div>
    ))}
  </div>
)

const meta = {
  title: 'Patterns/SplitView',
  component: SplitView,
  parameters: {
    layout: 'fullscreen',
    docs: {
      description: {
        component:
          'For working through records one by one (Inbox, Agents): the list on the left, the open record on the right, each scrolling on its own. The list is 448px wide from 1280px and 320px from 940px to 1279px; pages never set their own width, so every split list lines up. Below 940px, and on a touch screen whose short side is under 480px (a phone in landscape), they take turns: the record replaces the list and its own Back returns. Pass no empty message when the list is empty, so the record side stays blank instead of asking to pick something that is not there.',
      },
    },
  },
  args: {
    list,
    pane: (
      <div style={{ padding: 32 }}>
        <h2 style={{ margin: 0 }}>Research Analyst</h2>
        <p>The open record fills the rest of the width and scrolls on its own.</p>
      </div>
    ),
  },
} satisfies Meta<typeof SplitView>

export default meta
type Story = StoryObj<typeof meta>

export const Open: Story = {}

export const NothingOpen: Story = {
  args: {
    pane: null,
    empty: <StateView state="empty" message="Pick an agent to see what it does." />,
  },
}

export const EmptyList: Story = {
  args: {
    list: <StateView state="empty" message="Nobody has shared an agent with you yet." />,
    pane: null,
  },
}
