import type { Meta, StoryObj } from '@storybook/react-vite'
import { SpaceFolderCard } from './SpaceFolderCard'

const meta = {
  title: 'Patterns/SpaceFolderCard',
  component: SpaceFolderCard,
  parameters: {
    docs: {
      description: {
        component:
          'A Space in a card grid drawn as the card itself: the name sits under the tab, the pocket holds its first artifacts as sheets, and the frosted front grows to show details on hover (always on touch screens). An empty space shows a dashed sheet outline.',
      },
    },
  },
  decorators: [(Story) => <div style={{ width: 300, height: 300 }}>{Story()}</div>],
  args: {
    seed: 'space',
    head: <strong>Board packs</strong>,
    details: <span>3 artifacts</span>,
  },
} satisfies Meta<typeof SpaceFolderCard>

export default meta
type Story = StoryObj<typeof meta>

export const ThreeArtifacts: Story = {
  args: { titles: ['Q3 board deck', 'Q3 revenue review', 'Churn analysis Q3'] },
}

export const OneArtifact: Story = { args: { titles: ['Discovery call guide'] } }

export const Empty: Story = { args: { titles: [] } }
