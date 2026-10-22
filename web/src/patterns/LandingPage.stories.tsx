import type { Meta, StoryObj } from '@storybook/react-vite'
import { Button } from '@keboola/design'
import { BellRing } from '@keboola/design/icons'
import { AskBar } from './AskBar'
import {
  LandingBoard,
  LandingCard,
  LandingCardGrid,
  LandingCustomize,
  LandingEmpty,
  LandingGroup,
  LandingList,
  LandingPage,
  LandingArtifacts,
  LandingRunRow,
  LandingSection,
} from './LandingPage'
import { MetricTile, MetricTileAdd, MetricTileGrid, MetricTileSuggested } from './MetricTile'
import { Note } from './Note'

const meta = {
  title: 'Patterns/LandingPage',
  component: LandingPage,
  args: {
    title: 'Good morning, Dana',
    aside: (
      <Button variant="invisible" size="small">
        Customize
      </Button>
    ),
    hero: (
      <AskBar
        label="Ask Agnes"
        placeholder="Ask Agnes anything…"
        value=""
        onChange={() => undefined}
        onSend={() => undefined}
        suggestions={[
          {
            id: 'a',
            label: 'Which 4 invoices went overdue, and who owns them?',
            reason: 'From Daily overdue invoices',
            tone: 'good',
          },
          {
            id: 'b',
            label: 'Pick up: Why did MRR dip in March?',
            reason: 'Your chat · yesterday',
            tone: 'info',
          },
          { id: 'c', label: 'Summarize a document', reason: 'Suggested' },
        ]}
      />
    ),
    children: (
      <>
        <LandingSection title="Your numbers" aside="2 of 8">
          <MetricTileGrid label="Your numbers">
            <MetricTile
              label="Closed won last quarter"
              state={{
                kind: 'ready',
                value: '$2.29M',
                change: { movement: 'up', tone: 'good', text: '139% vs previous' },
              }}
            />
            <MetricTile label="Open support tickets" state={{ kind: 'ready', value: '29' }} />
          </MetricTileGrid>
        </LandingSection>
        <LandingCardGrid>
          <LandingCard
            title="Your day"
            icon={<BellRing size={18} />}
            count={3}
            link={{ label: 'All agents', href: '#' }}
          >
            Three approvals are waiting.
          </LandingCard>
        </LandingCardGrid>
      </>
    ),
  },
} satisfies Meta<typeof LandingPage>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = {}

export const WithNotice: Story = {
  args: {
    notice: (
      <Note
        tone="neutral"
        heading="Finish setting up Agnes"
        action={{ label: 'Connect a source →', href: '#' }}
      >
        4 of 6 steps done.
      </Note>
    ),
  },
}

export const Home: Story = {
  args: {
    children: (
      <>
        <LandingSection title="Your numbers">
          <MetricTileGrid label="Your numbers">
            <MetricTile
              label="Open support tickets"
              state={{
                kind: 'ready',
                value: '29',
                change: { movement: 'up', tone: 'bad', text: '6 vs last week' },
              }}
            />
            <MetricTileSuggested
              label="Daily overdue invoices"
              value="31,200 EUR"
              href="#"
              from="From Daily overdue invoices"
              at={new Date(Date.now() - 6 * 3_600_000).toISOString()}
            />
            <MetricTileAdd label="Add a number" onClick={() => undefined} />
          </MetricTileGrid>
        </LandingSection>
        <LandingBoard
          main={
            <LandingCard title="Needs you" link={{ label: 'All 2', href: '#' }}>
              <p className="landing-quiet">Nothing needs you. Your agents are running fine.</p>
            </LandingCard>
          }
          side={
            <LandingCard title="Today" link={{ label: 'All reports', href: '#' }}>
              <LandingGroup title="Agent runs">
                <LandingRunRow time="07:00" title="Morning variance scan" state="done" href="#" />
                <LandingRunRow
                  time="09:00"
                  title="Daily churn scan"
                  sub="Notion sign-in expired."
                  state="failed"
                  href="#"
                />
                <LandingRunRow time="17:00" title="Pipeline digest" state="next" href="#" />
              </LandingGroup>
              <LandingGroup title="Later">
                <LandingList label="Later runs" shown={1}>
                  {[
                    <LandingRunRow key="a" time="18:00" title="Cash check" state="next" href="#" />,
                    <LandingRunRow key="b" time="19:00" title="Churn scan" state="next" href="#" />,
                  ]}
                </LandingList>
              </LandingGroup>
            </LandingCard>
          }
        />
        <LandingSection title="Recent artifacts">
          <LandingArtifacts
            label="Artifacts you worked on recently"
            items={[
              {
                key: 'a',
                title: 'Board deck appendix',
                href: '#',
                seed: 'a',
                meta: 'You · 4 days ago',
              },
              {
                key: 'b',
                title: 'Northwind renewal model',
                href: '#',
                seed: 'b',
                kind: 'app',
                meta: 'Pipeline agent · yesterday',
              },
              {
                key: 'c',
                title: 'October close checklist',
                href: '#',
                seed: 'c',
                meta: 'You · 2 h ago',
              },
              {
                key: 'd',
                title: 'EMEA invoice aging',
                href: '#',
                seed: 'd',
                meta: 'You · last week',
              },
            ]}
          />
        </LandingSection>
      </>
    ),
  },
}

export const NoData: Story = {
  args: {
    children: (
      <LandingEmpty title="You don’t have access to any data yet">
        Your admin decides which data each team can use.
      </LandingEmpty>
    ),
  },
}

export const Board: Story = {
  args: {
    children: (
      <LandingBoard
        main={
          <LandingCard title="Your day" icon={<BellRing size={18} />} count={2}>
            Two agents need an answer.
          </LandingCard>
        }
        side={
          <LandingCard title="Today">
            <p className="landing-quiet">No agent runs scheduled today.</p>
          </LandingCard>
        }
        wide={
          <LandingSection title="Your numbers" aside="2 of 8 pinned">
            <MetricTileGrid label="Your numbers">
              <MetricTile label="Open support tickets" state={{ kind: 'ready', value: '29' }} />
              <MetricTile label="Accounts at risk" state={{ kind: 'ready', value: '2' }} />
            </MetricTileGrid>
          </LandingSection>
        }
      />
    ),
  },
}

export const Customize: Story = {
  args: {
    children: (
      <LandingCustomize
        open
        onOpenChange={() => undefined}
        title="Customize Home"
        onToggle={() => undefined}
        groups={[
          {
            title: 'Sections',
            items: [
              { key: 'numbers', label: 'Your numbers', checked: true },
              { key: 'needs', label: 'Needs you', checked: true },
              { key: 'today', label: 'Today', checked: false },
            ],
          },
          {
            title: 'Show in Today',
            description: 'Only you see these.',
            items: [
              { key: 'runs', label: 'Agent runs', checked: true },
              { key: 'meeting', label: 'Meetings · Google Calendar', checked: true },
              {
                key: 'more:slack',
                label: 'Messages · Slack',
                description: 'Coming with Slack',
                checked: false,
                disabled: true,
              },
            ],
          },
        ]}
      />
    ),
  },
}
