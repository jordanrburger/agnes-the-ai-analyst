import type { Meta, StoryObj } from '@storybook/react-vite'
import { KindSketch } from './KindSketch'

const meta = {
  title: 'Patterns/KindSketch',
  component: KindSketch,
  parameters: {
    docs: {
      description: {
        component:
          'The cover an artifact tile shows when it has no cover image: a small window or slide with the artifact’s title on a field in its kind’s colour, then a layout for the kind. The layout and the colour field are seeded by the artifact, so neighbours differ and a reload keeps them. Decorative; the caption under the tile carries the name.',
      },
    },
  },
  decorators: [(Story) => <div style={{ width: 300, aspectRatio: '4 / 3' }}>{Story()}</div>],
  args: { seed: 'a1', title: 'Q3 revenue review', kind: 'page' },
} satisfies Meta<typeof KindSketch>

export default meta
type Story = StoryObj<typeof meta>

export const Page: Story = {}

export const Report: Story = { args: { kind: 'report' } }

export const Deck: Story = { args: { kind: 'deck', title: 'Board pack 2026' } }

export const Sheet: Story = { args: { kind: 'sheet', title: 'Pricing tiers 2027' } }

export const App: Story = { args: { kind: 'app', title: 'Customer health dashboard' } }
