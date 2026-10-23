import { Plus } from '@keboola/design/icons'
import type { Meta, StoryObj } from '@storybook/react-vite'
import { ConnectTile, CtaTile } from './ConnectTile'
import { LandingCard } from './LandingPage'
import { LogoOrMonogram } from './LogoOrMonogram'
import { MetricTileAdd, MetricTileGrid } from './MetricTile'

const calendar = (
  <LogoOrMonogram
    name="Google Calendar"
    src="/static/icons/mcp/google-calendar.svg"
    seed="google-calendar"
    size={40}
  />
)
const linear = (
  <LogoOrMonogram name="Linear" src="/static/icons/mcp/linear.svg" seed="linear" size={40} />
)

const meta = {
  title: 'Patterns/ConnectTile',
  component: ConnectTile,
  args: {
    logo: calendar,
    name: 'Google Calendar',
    value: 'See today’s meetings and join calls from Home',
    href: '#connect',
  },
} satisfies Meta<typeof ConnectTile>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = {}

export const Expired: Story = {
  args: { expired: true },
}

export const InCards: Story = {
  render: () => (
    <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 16, maxWidth: 900 }}>
      <LandingCard title="Today">
        <ConnectTile
          logo={calendar}
          name="Google Calendar"
          value="See today’s meetings and join calls from Home"
          href="#calendar"
        />
      </LandingCard>
      <LandingCard title="Tasks">
        <ConnectTile
          logo={linear}
          name="Linear"
          value="See your open issues and what’s due from Home"
          href="#linear"
          expired
        />
      </LandingCard>
    </div>
  ),
}

export const SameFamilyAsAddANumber: Story = {
  render: () => (
    <div style={{ display: 'grid', gap: 16, maxWidth: 900 }}>
      <MetricTileGrid label="Numbers">
        <MetricTileAdd
          label="Add a number"
          hint="Pin one from an artifact with live data"
          onClick={() => undefined}
        />
      </MetricTileGrid>
      <CtaTile mark={<Plus size={18} />} title="Any call to action" hint="One muted line" />
    </div>
  ),
}
