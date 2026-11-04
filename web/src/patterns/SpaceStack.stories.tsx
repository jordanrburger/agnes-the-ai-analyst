import type { Meta, StoryObj } from '@storybook/react-vite'
import { SpaceStack } from './SpaceStack'

const tile = (label: string, hue: number) =>
  `data:image/svg+xml;utf8,${encodeURIComponent(
    `<svg xmlns="http://www.w3.org/2000/svg" width="480" height="300"><rect width="480" height="300" fill="hsl(${hue} 40% 96%)"/><text x="24" y="48" font-family="sans-serif" font-size="22" fill="#222">${label}</text></svg>`,
  )}`

const meta = {
  title: 'Patterns/SpaceStack',
  component: SpaceStack,
  parameters: {
    docs: {
      description: {
        component:
          'The cover of a Space in a list: the covers of its first documents stacked like a deck, so a space reads as a container at a glance. An empty space shows the layers mark.',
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

export const OneDocument: Story = {
  args: { covers: [{ id: 'a', src: tile('Travel rules', 210), title: 'Travel rules' }] },
}

export const Empty: Story = { args: { covers: [] } }
