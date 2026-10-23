import type { Meta, StoryObj } from '@storybook/react-vite'
import { ArtifactCover } from './ArtifactCover'

const meta = {
  title: 'Patterns/ArtifactCover',
  component: ArtifactCover,
  args: { title: 'Quarterly pipeline planner', kind: 'app', seed: 'app:pipeline-planner' },
  argTypes: { kind: { control: 'inline-radio', options: ['app', 'page'] } },
  decorators: [
    (Story) => (
      <div style={{ width: 300 }}>
        <Story />
      </div>
    ),
  ],
} satisfies Meta<typeof ArtifactCover>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = {}

const ITEMS = [
  { title: 'Quarterly pipeline planner', kind: 'app', seed: 'a' },
  { title: 'Churn explorer', kind: 'app', seed: 'b' },
  { title: 'Support intake form', kind: 'app', seed: 'c' },
  { title: 'Board pack, October', kind: 'page', seed: 'd' },
  { title: 'Weekly revenue review with a long title that wraps', kind: 'page', seed: 'e' },
  { title: 'Hiring plan', kind: 'page', seed: 'f' },
] as const

export const Grid: Story = {
  decorators: [],
  render: () => (
    <div
      style={{
        display: 'grid',
        gap: 20,
        gridTemplateColumns: 'repeat(auto-fill, minmax(260px, 1fr))',
        maxWidth: 900,
      }}
    >
      {ITEMS.map((item) => (
        <div key={item.seed} style={{ borderRadius: 16, overflow: 'hidden' }}>
          <ArtifactCover {...item} />
        </div>
      ))}
    </div>
  ),
}
