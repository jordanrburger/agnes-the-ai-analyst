import type { Meta, StoryObj } from '@storybook/react-vite'
import { AgentAvatar, type AgentAvatarState } from './AgentAvatar'
import { AGENT_COLORS, agentColorFor } from './identityColors'

const STATES: AgentAvatarState[] = [
  'idle',
  'thinking',
  'working',
  'responding',
  'success',
  'attention',
  'error',
  'offline',
]
const SEEDS = [
  'b93e4027-845b-44c0-bd22-667d60de9384',
  'cb5cdb96-2fcd-4450-a466-3ef788c66eac',
  '89141239-750a-4bff-ad10-12602308c7fa',
  '9baccaf2-935f-4463-90b5-8b4c8b78c697',
  '4cd0d1d7-960b-4a43-9e39-ed96d6c02701',
  'invoice-lookup',
  'pipeline-digest',
  'partner-deal-desk',
]

const meta = {
  title: 'Patterns/AgentAvatar',
  component: AgentAvatar,
  args: { seed: SEEDS[0]!, size: 64, state: 'idle', kind: 'named', plate: false },
  argTypes: {
    state: { control: 'select', options: STATES },
    kind: { control: 'inline-radio', options: ['named', 'default', 'gone'] },
    size: { control: { type: 'range', min: 20, max: 128, step: 4 } },
  },
} satisfies Meta<typeof AgentAvatar>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = {}

export const States: Story = {
  render: (args) => (
    <div style={{ display: 'flex', gap: 32, alignItems: 'center' }}>
      {STATES.map((state) => (
        <div key={state} style={{ display: 'grid', justifyItems: 'center', gap: 8 }}>
          <AgentAvatar {...args} state={state} />
          <small>{state}</small>
        </div>
      ))}
    </div>
  ),
}

export const Kinds: Story = {
  render: (args) => (
    <div style={{ display: 'flex', gap: 24, alignItems: 'center' }}>
      <AgentAvatar {...args} kind="named" />
      <AgentAvatar {...args} kind="default" />
      <AgentAvatar {...args} kind="gone" />
      <AgentAvatar {...args} plate />
    </div>
  ),
}

export const PageLead: Story = {
  parameters: {
    docs: {
      description: {
        story:
          'Leading an agent page: a live agent (ready, running, needs you, failed) wears its glow; a draft and an unavailable agent do not.',
      },
    },
  },
  render: (args) => (
    <div style={{ display: 'flex', gap: 56, alignItems: 'center', padding: 32 }}>
      {(
        [
          ['Ready', { state: 'idle', glow: true }],
          ['Needs you', { state: 'attention', glow: true }],
          ['Failed', { state: 'error', glow: true }],
          ['Draft', { state: 'idle', glow: false }],
          ['Unavailable', { kind: 'gone', glow: true }],
        ] as const
      ).map(([label, extra]) => (
        <div key={label} style={{ display: 'grid', justifyItems: 'center', gap: 12 }}>
          <AgentAvatar {...args} size={88} awake track {...extra} />
          <small>{label}</small>
        </div>
      ))}
    </div>
  ),
}

export const Sizes: Story = {
  render: (args) => (
    <div style={{ display: 'flex', gap: 24, alignItems: 'end' }}>
      {[20, 28, 40, 52, 64, 96].map((size) => (
        <AgentAvatar key={size} {...args} size={size} />
      ))}
    </div>
  ),
}

export const Gallery: Story = {
  parameters: {
    docs: {
      description: {
        story: 'One agent per identity colour. Hover any of them: it lifts and looks up.',
      },
    },
  },
  render: () => (
    <div style={{ display: 'flex', flexWrap: 'wrap', gap: 16 }}>
      <AgentAvatar seed="" kind="default" size={48} />
      {AGENT_COLORS.map((c) => {
        let seed: string = c.name
        for (let n = 0; agentColorFor(seed).name !== c.name; n++) seed = `${c.name}-${n}`
        return <AgentAvatar key={c.name} seed={seed} size={48} />
      })}
    </div>
  ),
}

export const Seeds: Story = {
  render: () => (
    <div style={{ display: 'flex', gap: 16 }}>
      {SEEDS.map((seed) => (
        <AgentAvatar key={seed} seed={seed} size={48} />
      ))}
    </div>
  ),
}
