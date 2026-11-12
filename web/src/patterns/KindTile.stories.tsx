import type { Meta, StoryObj } from '@storybook/react-vite'
import { KindTile, type KindTileProps } from './KindTile'

const KINDS: KindTileProps['kind'][] = ['agent', 'data', 'library', 'memory', 'skill', 'group']

const meta = {
  title: 'Patterns/KindTile',
  component: KindTile,
  args: { kind: 'data', size: 32 },
  argTypes: {
    kind: { control: 'select', options: KINDS },
    size: { control: 'inline-radio', options: [20, 32, 44] },
  },
} satisfies Meta<typeof KindTile>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = {}

export const AllKindsAndSizes: Story = {
  render: () => (
    <div style={{ display: 'grid', gap: 12 }}>
      {([44, 32, 20] as const).map((size) => (
        <div key={size} style={{ display: 'flex', gap: 12, alignItems: 'center' }}>
          {KINDS.map((kind) => (
            <KindTile key={kind} kind={kind} size={size} />
          ))}
        </div>
      ))}
    </div>
  ),
}
