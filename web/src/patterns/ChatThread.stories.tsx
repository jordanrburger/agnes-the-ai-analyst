import type { Meta, StoryObj } from '@storybook/react-vite'
import { Badge, Button } from '@keboola/design'
import { Copy, File, Hand, Lightbulb, ListChecks } from '@keboola/design/icons'
import { useState } from 'react'
import {
  ChatAgentChip,
  ChatAnswerFoot,
  ChatAnswerActions,
  ChatAnswerFrame,
  ChatCardEyebrow,
  ChatFootPanel,
  ChatFootToggle,
  ChatDock,
  ChatFileCards,
  ChatFootToggles,
  ChatInlineNotice,
  ChatProcess,
  ChatStarterChips,
  ChatSuggestions,
  ChatThinking,
  ChatThreadHeader,
} from './ChatThread'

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
        <Button variant="invisible" size="small">
          <Copy aria-hidden />
          <span className="chat-thread-header__label">Copy transcript</span>
        </Button>
      </>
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
      <ChatAnswerActions time="Today 9:28 PM">
        <Button variant="invisible" size="small">
          <Copy aria-hidden />
          Copy
        </Button>
      </ChatAnswerActions>
    </ChatAnswerFrame>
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
    <ChatInlineNotice
      tone="warn"
      details="503 Service Unavailable"
      action={{ label: 'Retry', onClick: () => {} }}
    >
      The AI model is busy right now. Nothing is wrong on your side, so try again in a moment.
    </ChatInlineNotice>
  ),
}

export const FileCards: Story = {
  args: { title: '', chip: null },
  render: () => (
    <ChatFileCards
      items={[
        { id: 'deck', name: 'deck.pptx', kind: 'PPTX', meta: '1.2 MB', onOpen: () => {} },
        { id: 'report', name: 'report.docx', kind: 'DOCX', meta: '84 KB', onOpen: () => {} },
      ]}
    />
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
