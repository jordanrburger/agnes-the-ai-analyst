import type { Meta, StoryObj } from '@storybook/react-vite'
import { Badge, Button } from '@keboola/design'
import {
  ChartLine,
  Copy,
  Database,
  File,
  Hand,
  Lightbulb,
  ListChecks,
  PanelRight,
  Table2,
} from '@keboola/design/icons'
import { useState } from 'react'
import {
  ChatAgentChip,
  ChatAnswerFoot,
  ChatAnswerActions,
  ChatTimeMark,
  ChatAnswerFrame,
  ChatCardEyebrow,
  ChatDataTable,
  ChatFootPanel,
  ChatFootHover,
  ChatFootToggle,
  ChatDock,
  ChatFootToggles,
  ChatInlineNotice,
  ChatProcess,
  ChatSourceList,
  ChatStarterChips,
  ChatSuggestions,
  ChatThinking,
  ChatThreadHeader,
} from './ChatThread'
import { ChatCaption } from './ChatBlocks'

const meta = {
  title: 'Patterns/ChatThread',
  component: ChatThreadHeader,
  parameters: { layout: 'padded' },
} satisfies Meta<typeof ChatThreadHeader>

export default meta
type Story = StoryObj<typeof meta>

const AGNES = { label: 'Agnes', seed: 'agnes', isDefault: true }

export const Header: Story = {
  args: {
    title: 'Revenue by market',
    chip: <ChatAgentChip agent={AGNES} />,
    actions: (
      <>
        <Button variant="invisible" size="small">
          <File aria-hidden />
          <span className="chat-thread-header__label">Files</span>
        </Button>
      </>
    ),
    menu: [{ label: 'Copy transcript', onSelect: () => {} }],
    panelToggle: (
      <Button variant="invisible" size="small">
        <PanelRight aria-hidden />
        <span className="chat-thread-header__label">Agent panel</span>
      </Button>
    ),
  },
}

function FootDemo() {
  const [trail, setTrail] = useState(false)
  const [assumptions, setAssumptions] = useState(false)
  return (
    <ChatAnswerFoot
      row={
        <>
          <span>
            Sources <Badge color="gray-inverse">orders</Badge>
          </span>
          <ChatFootToggles>
            <ChatFootToggle
              icon={<ListChecks aria-hidden />}
              label="How I got this"
              open={trail}
              controls="story-trail"
              onToggle={() => setTrail((value) => !value)}
            />
            <ChatFootToggle
              icon={<Lightbulb aria-hidden />}
              label="Assumptions"
              count={3}
              note="1 on own judgment"
              open={assumptions}
              controls="story-assumptions"
              onToggle={() => setAssumptions((value) => !value)}
            />
          </ChatFootToggles>
        </>
      }
    >
      <ChatFootPanel id="story-trail" open={trail}>
        Queried orders, grouped by market, last calendar month.
      </ChatFootPanel>
      <ChatFootPanel id="story-assumptions" open={assumptions}>
        Revenue is net of refunds. Months follow the calendar.
      </ChatFootPanel>
    </ChatAnswerFoot>
  )
}

export const AnswerFoot: Story = {
  args: { title: '', chip: null },
  render: () => <FootDemo />,
}

export const Suggestions: Story = {
  args: { title: '', chip: null },
  render: () => (
    <ChatAnswerFrame
      latest
      after={
        <ChatSuggestions
          items={['Break revenue down by country', 'Chart the last 90 days']}
          onPick={() => {}}
        />
      }
    >
      <p>Revenue last month was 4.2M CZK, up 8% on the month before.</p>
      <ChatAnswerActions>
        <Button variant="invisible" size="small">
          <Copy aria-hidden />
          Copy
        </Button>
      </ChatAnswerActions>
    </ChatAnswerFrame>
  ),
}

export const TimeMark: Story = {
  args: { title: '', chip: null },
  render: () => (
    <div className="tw:flex tw:flex-col tw:gap-6">
      <ChatTimeMark value="2026-11-24T22:44:00" now={new Date('2026-12-01T12:00:00')} />
      <p>The routine is ready. I will ask here before anything is sent.</p>
      <ChatTimeMark value="2026-11-30T09:04:00" now={new Date('2026-12-01T12:00:00')} />
      <p>The reply to your claim arrived. Nothing is needed from you.</p>
      <ChatTimeMark value="2026-12-01T11:12:00" now={new Date('2026-12-01T12:00:00')} />
      <p>Jobs last week were up 4% on the week before.</p>
    </div>
  ),
}

export const DataTable: Story = {
  args: { title: '', chip: null },
  render: () => (
    <div style={{ maxWidth: 720 }}>
      <ChatDataTable
        columns={[
          { key: 'country', label: 'Country' },
          { key: 'sessions', label: 'Sessions', numeric: true },
        ]}
        rows={[
          ['CZ', '1,204'],
          ['DE', '998'],
          ['US', '542'],
        ]}
        caption={
          <ChatCaption
            icon={<Table2 />}
            title="Web sessions"
            meta="3 rows"
            actions={
              <Button variant="invisible" size="icon-xs" aria-label="Copy table">
                <Copy aria-hidden />
              </Button>
            }
          />
        }
      />
    </div>
  ),
}

export const StarterChips: Story = {
  args: { title: '', chip: null },
  render: () => (
    <ChatStarterChips
      items={[
        {
          id: 'connect',
          label: 'How do I connect our data?',
          reason: 'What Agnes needs, and in what order',
        },
        {
          id: 'ask',
          label: 'What will people be able to ask?',
          reason: 'What Agnes can answer once data is connected',
        },
      ]}
      onPick={() => {}}
    />
  ),
}

export const CardEyebrow: Story = {
  args: { title: '', chip: null },
  render: () => (
    <ChatDock label="Waiting for your answer">
      <ChatCardEyebrow icon={<Hand aria-hidden />}>Agnes needs your OK</ChatCardEyebrow>
    </ChatDock>
  ),
}

export const InlineNotice: Story = {
  args: { title: '', chip: null },
  render: () => (
    <div style={{ display: 'grid', gap: 16, maxWidth: 720 }}>
      <ChatInlineNotice
        tone="warn"
        details="overloaded_error: 529 Overloaded"
        action={{ label: 'Ask again', onClick: () => {} }}
      >
        The AI model is busy, so this answer stopped. Nothing is wrong on your side.
      </ChatInlineNotice>
      <ChatInlineNotice
        tone="info"
        action={{ label: 'Connect Linear', href: '/library?view=connections', external: true }}
      >
        Linear isn't connected for you yet, so Agnes couldn't look there.
      </ChatInlineNotice>
      <ChatInlineNotice
        tone="info"
        action={{ label: 'Show headcount by team', keyshortcuts: '1', onClick: () => {} }}
        secondaryAction={{ label: 'Ask an admin', keyshortcuts: '2', onClick: () => {} }}
        actionFirst
        actionsLabel="You could:"
      >
        Payroll isn't connected, so salaries aren't something Agnes can look up.
      </ChatInlineNotice>
      <ChatInlineNotice tone="stopped" action={{ label: 'Ask again', onClick: () => {} }}>
        Stopped
      </ChatInlineNotice>
      <ChatInlineNotice tone="waiting">Waiting</ChatInlineNotice>
    </div>
  ),
}

export const Process: Story = {
  args: { title: '', chip: null },
  render: () => (
    <ChatProcess>
      <span>2 steps</span>
    </ChatProcess>
  ),
}

export const Thinking: Story = {
  args: { title: '', chip: null },
  render: () => (
    <div className="tw:flex tw:flex-col tw:gap-4">
      <ChatThinking label="Getting the agent ready…" moment="connecting" />
      <ChatThinking label="Thinking…" />
      <ChatThinking label="Querying data…" moment="searching" />
    </div>
  ),
}

const SOURCE_GROUPS = [
  {
    id: 'used',
    label: 'Used to answer',
    items: [
      {
        id: 'orders',
        icon: <Table2 size={14} />,
        label: 'orders',
        kind: 'table',
        onOpen: () => {},
      },
      {
        id: 'net-revenue',
        icon: <ChartLine size={14} />,
        label: 'Net revenue',
        kind: 'metric',
        onOpen: () => {},
      },
    ],
  },
  {
    id: 'unchecked',
    label: 'Named in the answer, not checked',
    note: 'The answer named these, but nothing opened them while answering.',
    items: [
      {
        id: 'fx',
        icon: <Table2 size={14} />,
        label: 'fx_rates_daily',
        kind: 'table',
        onOpen: () => {},
      },
    ],
  },
]

export const SourceList: Story = {
  args: { title: '', chip: null },
  render: () => (
    <div style={{ width: 360 }}>
      <ChatSourceList groups={SOURCE_GROUPS} />
    </div>
  ),
}

export const SourcesOnHover: Story = {
  args: { title: '', chip: null },
  render: () => (
    <div style={{ paddingTop: 240 }}>
      <ChatFootHover
        icon={<Database aria-hidden />}
        label="3 sources"
        note="1 not checked"
        after="1 assumption"
        title="Sources"
      >
        {() => <ChatSourceList groups={SOURCE_GROUPS} />}
      </ChatFootHover>
    </div>
  ),
}
