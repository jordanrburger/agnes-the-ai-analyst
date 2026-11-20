import type { Meta, StoryObj } from '@storybook/react-vite'
import { SpaceStack } from './SpaceStack'

const meta = {
  title: 'Patterns/SpaceStack',
  component: SpaceStack,
  parameters: {
    docs: {
      description: {
        component:
          'The cover of a Space in a list: a folder holding its first artifacts as paper sheets, so a space reads as a container and an artifact as a loose sheet. Hovering the card tilts the flap open and lifts the sheets. An empty space is an empty folder.',
      },
    },
  },
  decorators: [(Story) => <div style={{ width: 320 }}>{Story()}</div>],
} satisfies Meta<typeof SpaceStack>

export default meta
type Story = StoryObj<typeof meta>

export const ThreeDocuments: Story = {
  args: {
    covers: [
      { id: 'a', title: 'Travel rules' },
      { id: 'b', title: 'Expense policy' },
      { id: 'c', title: 'Team policies' },
    ],
  },
}

const picture = (hue: number) =>
  `data:image/svg+xml,${encodeURIComponent(
    `<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="630"><rect width="1200" height="630" fill="hsl(${hue} 60% 70%)"/></svg>`,
  )}`

export const MemberPictures: Story = {
  args: {
    covers: [
      { id: 'a', title: 'Travel rules', picture: picture(210) },
      { id: 'b', title: 'Expense policy' },
      { id: 'c', title: 'Team policies', picture: picture(30) },
    ],
  },
}

export const OneDocument: Story = {
  args: { covers: [{ id: 'a', title: 'Travel rules' }] },
}

export const Empty: Story = { args: { covers: [] } }
