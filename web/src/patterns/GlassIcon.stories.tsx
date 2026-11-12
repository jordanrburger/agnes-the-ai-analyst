import type { Meta, StoryObj } from '@storybook/react-vite'
import { CalendarCheck, Sparkles } from '@keboola/design/icons'
import { GlassIcon } from './GlassIcon'
import { KindTile, type KindTileProps } from './KindTile'

const KINDS: KindTileProps['kind'][] = ['agent', 'data', 'library', 'memory', 'skill', 'group']

const meta = {
  title: 'Patterns/GlassIcon',
  component: GlassIcon,
  args: {
    size: 36,
    radius: 12,
    colour: 'var(--ds-ai-blue)',
    soft: 'color-mix(in srgb, var(--ds-ai-blue) 10%, var(--ds-surface))',
    ink: 'var(--ds-ai-blue)',
    children: <Sparkles size={18} />,
  },
} satisfies Meta<typeof GlassIcon>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = {}

export const HomeSectionsAndKinds: Story = {
  render: (args) => (
    <div style={{ display: 'grid', gap: 16 }}>
      <div style={{ display: 'flex', gap: 16 }}>
        <GlassIcon {...args} />
        <GlassIcon
          {...args}
          colour="var(--ds-ai-violet)"
          soft="color-mix(in srgb, var(--ds-ai-violet) 12%, var(--ds-surface))"
          ink="var(--ds-ai-violet)"
        >
          <CalendarCheck size={18} />
        </GlassIcon>
      </div>
      {([44, 32, 24] as const).map((size) => (
        <div key={size} style={{ display: 'flex', gap: 16 }}>
          {KINDS.map((kind) => (
            <KindTile key={kind} kind={kind} size={size} />
          ))}
        </div>
      ))}
    </div>
  ),
}
