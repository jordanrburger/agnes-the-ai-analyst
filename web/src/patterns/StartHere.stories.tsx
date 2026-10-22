import { Bot, ChartLine, MessageCircle } from '@keboola/design/icons'
import type { Meta, StoryObj } from '@storybook/react-vite'
import { ConnectTile, CtaTile } from './ConnectTile'
import { LandingCard } from './LandingPage'
import { LogoOrMonogram } from './LogoOrMonogram'
import { SectionFailed } from './SectionEmpty'
import { StartHere } from './StartHere'

const ask = (
  <CtaTile
    key="ask"
    mark={<MessageCircle size={18} />}
    title="Ask Agnes about your data"
    hint="Start with a quick tour of what you can explore"
    onClick={() => undefined}
  />
)
const agent = (
  <CtaTile
    key="agent"
    mark={<Bot size={18} />}
    title="Set up an agent"
    hint="An assistant that does a recurring job for you"
    href="#agents"
  />
)
const pin = (
  <CtaTile
    key="pin"
    mark={<ChartLine size={18} />}
    title="Pin a number"
    hint="Keep a number you check every day live here"
    onClick={() => undefined}
  />
)
const linear = (
  <ConnectTile
    key="linear"
    logo={
      <LogoOrMonogram name="Linear" src="/static/icons/mcp/linear.svg" seed="linear" size={40} />
    }
    name="Linear"
    value="See your open issues and what’s due from Home"
    href="#linear"
  />
)

const meta = {
  title: 'Patterns/StartHere',
  component: StartHere,
  args: {
    line: 'Your Home fills in as you use Agnes',
    children: [ask, agent, pin, linear],
  },
} satisfies Meta<typeof StartHere>

export default meta
type Story = StoryObj<typeof meta>

export const FourSteps: Story = {}

export const ThreeSteps: Story = {
  args: { children: [ask, agent, linear] },
}

export const WithOneSection: Story = {
  args: {
    children: [ask, agent, pin],
    lead: (
      <LandingCard title="New for you" link={{ label: 'Inbox', href: '#inbox' }}>
        <SectionFailed title="Your updates didn’t load" onRetry={() => undefined} />
      </LandingCard>
    ),
  },
}
