import type { Meta, StoryObj } from '@storybook/react-vite'
import { KindGlyph, type KindGlyphProps } from './KindGlyph'

const KINDS: KindGlyphProps['kind'][] = [
  'group',
  'doc',
  'plugins',
  'memory',
  'agent',
  'data',
  'library',
  'recipe',
  'skill',
  'table',
  'connection',
  'app',
  'collection',
  'metric',
  'flag',
  'bulb',
  'app',
  'fallback',
]

const frame = { display: 'inline-flex', width: 24, height: 24, color: 'var(--ds-text-muted)' }

const meta = {
  title: 'Patterns/KindGlyph',
  component: KindGlyph,
  args: { kind: 'group' },
  argTypes: { kind: { control: 'select', options: KINDS } },
  render: (args) => (
    <span style={frame}>
      <KindGlyph {...args} />
    </span>
  ),
} satisfies Meta<typeof KindGlyph>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = {}

export const AllKinds: Story = {
  render: () => (
    <div style={{ display: 'flex', gap: 24, flexWrap: 'wrap' }}>
      {KINDS.map((kind) => (
        <figure key={kind} style={{ display: 'grid', justifyItems: 'center', gap: 6, margin: 0 }}>
          <span style={frame}>
            <KindGlyph kind={kind} />
          </span>
          <figcaption>{kind}</figcaption>
        </figure>
      ))}
    </div>
  ),
}

export const InLabelledAvatar: Story = {
  render: (args) => (
    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}>
      <span
        role="img"
        aria-label="Group"
        style={{
          ...frame,
          width: 32,
          height: 32,
          padding: 6,
          boxSizing: 'border-box',
          borderRadius: '50%',
          background: 'var(--ds-surface-sunken)',
        }}
      >
        <KindGlyph {...args} />
      </span>
      Finance analysts
    </span>
  ),
}
