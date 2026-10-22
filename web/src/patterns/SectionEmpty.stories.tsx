import { Button } from '@keboola/design'
import { CalendarCheck, ChartLine, Coffee, Inbox } from '@keboola/design/icons'
import type { Meta, StoryObj } from '@storybook/react-vite'
import { LandingCard } from './LandingPage'
import { SectionEmpty, SectionFailed } from './SectionEmpty'

const meta = {
  title: 'Patterns/SectionEmpty',
  component: SectionEmpty,
  args: {
    icon: <Inbox />,
    title: 'You’re caught up',
    children: 'Updates on artifacts, agents and shares you follow show up here.',
  },
} satisfies Meta<typeof SectionEmpty>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = {}

export const WithAction: Story = {
  args: {
    icon: <ChartLine />,
    title: 'No numbers pinned yet',
    children: 'Pin the numbers you check every day and they stay live here.',
    action: (
      <Button variant="secondary" size="small">
        Add a number
      </Button>
    ),
  },
}

export const InCards: Story = {
  render: () => (
    <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 16, maxWidth: 900 }}>
      <LandingCard title="Needs you">
        <SectionEmpty icon={<Coffee />} title="Nothing needs you">
          Approvals, failed runs and requests waiting on you land here.
        </SectionEmpty>
      </LandingCard>
      <LandingCard title="Today">
        <SectionEmpty icon={<CalendarCheck />} title="Your day is clear">
          Today’s meetings and scheduled agent runs show up here.
        </SectionEmpty>
      </LandingCard>
    </div>
  ),
}

export const Failed: Story = {
  render: () => (
    <div style={{ display: 'grid', gap: 16, maxWidth: 900 }}>
      <LandingCard title="New for you">
        <SectionFailed title="Your updates didn’t load" onRetry={() => undefined} />
      </LandingCard>
      <SectionFailed title="Your numbers didn’t load" onRetry={() => undefined} />
    </div>
  ),
}
