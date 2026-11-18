import type { Meta, StoryObj } from '@storybook/react-vite'
import { SpaceFolderCard } from './SpaceFolderCard'

const meta = {
  title: 'Patterns/SpaceFolderCard',
  component: SpaceFolderCard,
  parameters: {
    docs: {
      description: {
        component:
          'A Space as a folder-shaped tile: the pocket holds its first artifacts as named sheets, the frosted front carries its count, and its name sits in the caption under the tile like any artifact. Hovering lifts the sheets; an empty space shows a dashed sheet outline.',
      },
    },
  },
  decorators: [(Story) => <div style={{ width: 300 }}>{Story()}</div>],
  args: {
    seed: 'space',
    label: <span>3 artifacts</span>,
  },
} satisfies Meta<typeof SpaceFolderCard>

export default meta
type Story = StoryObj<typeof meta>

export const ThreeArtifacts: Story = {
  args: { titles: ['Q3 board deck', 'Q3 revenue review', 'Churn analysis Q3'] },
}

export const OneArtifact: Story = { args: { titles: ['Discovery call guide'] } }

export const Empty: Story = { args: { titles: [] } }
