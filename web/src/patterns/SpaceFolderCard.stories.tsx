import type { Meta, StoryObj } from '@storybook/react-vite'
import { SpaceFolderCard } from './SpaceFolderCard'

const meta = {
  title: 'Patterns/SpaceFolderCard',
  component: SpaceFolderCard,
  parameters: {
    docs: {
      description: {
        component:
          'A Space as a folder-shaped tile: the pocket holds its first artifacts as named sheets, a plain front flap closes it, and its name and count sit in the caption under the tile like any artifact. Hovering lifts the sheets; an empty space shows a dashed sheet outline.',
      },
    },
  },
  decorators: [(Story) => <div style={{ width: 300 }}>{Story()}</div>],
  args: {
    seed: 'space',
  },
} satisfies Meta<typeof SpaceFolderCard>

export default meta
type Story = StoryObj<typeof meta>

export const ThreeArtifacts: Story = {
  args: { titles: ['Q3 board deck', 'Q3 revenue review', 'Churn analysis Q3'] },
}

const picture = (hue: number) =>
  `data:image/svg+xml,${encodeURIComponent(
    `<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="630"><rect width="1200" height="630" fill="hsl(${hue} 60% 70%)"/></svg>`,
  )}`

export const MemberPictures: Story = {
  args: {
    titles: ['Q3 board deck', 'Q3 revenue review', 'Churn analysis Q3'],
    pictures: [picture(210), null, picture(30)],
  },
}

export const OneArtifact: Story = { args: { titles: ['Discovery call guide'] } }

export const Empty: Story = { args: { titles: [] } }
