import { Button, ButtonInline } from '@keboola/design'
import { BrainIcon, CpuIcon, GaugeIcon, Link2Icon, RepeatIcon } from '@keboola/design/icons'
import type { Meta, StoryObj } from '@storybook/react-vite'
import { AgentAvatar } from './AgentAvatar'
import {
  AgentSteps,
  ChangedWords,
  ChangeRow,
  ChatCard,
  ChatCardActions,
  ChatCardHead,
  ChatCardStage,
  ChatFold,
  ChatOption,
  MarginNote,
  MarkBadge,
  PairNode,
  PairStage,
  WeekStrip,
} from './ChatCards'
import { LogoOrMonogram } from './LogoOrMonogram'

const meta = {
  title: 'Patterns/ChatCards',
  component: ChatCard,
  decorators: [
    (Story) => (
      <div style={{ maxWidth: 640 }}>
        <Story />
      </div>
    ),
  ],
} satisfies Meta<typeof ChatCard>

export default meta
type Story = StoryObj<typeof meta>

const noop = () => undefined

export const Question: Story = {
  args: { label: 'Question', children: null },
  render: () => (
    <ChatCard label="Question from Weekly pipeline digest">
      <ChatCardHead
        mark={<AgentAvatar seed="digest" size={28} state="attention" />}
        title="Weekly pipeline digest asks you"
        sub="Waiting for your answer."
      />
      <div style={{ display: 'grid', gap: 8 }}>
        <ChatOption
          label="Include them"
          text="Acme Corp and Nordlys are added to this week"
          onClick={noop}
        />
        <ChatOption
          label="Leave for next week"
          text="This week’s digest goes out as is"
          onClick={noop}
        />
      </div>
      <ChatCardActions>
        <ButtonInline color="link">Write my own answer</ButtonInline>
      </ChatCardActions>
    </ChatCard>
  ),
}

export const Schedule: Story = {
  args: { label: 'Schedule', children: null },
  render: () => (
    <ChatCard label="Schedule proposal">
      <ChatCardHead
        mark={<AgentAvatar seed="digest" size={28} />}
        title="Weekly pipeline digest wants to change a schedule"
        sub="Monday digest"
      />
      <ChatCardStage>
        <WeekStrip
          rows={[
            { label: 'Now', days: new Set([0]), time: '7:00', was: true },
            { label: 'New', days: new Set([0, 1, 2, 3, 4]), time: '8:00' },
          ]}
        />
      </ChatCardStage>
      <ChatCardActions note="Expires in 23 hours">
        <Button size="small" variant="secondary">
          Decline
        </Button>
        <Button size="small">Apply</Button>
      </ChatCardActions>
    </ChatCard>
  ),
}

export const Settings: Story = {
  args: { label: 'Settings', children: null },
  render: () => (
    <ChatCard label="Settings change">
      <ChatCardStage>
        <ChangeRow
          icon={<GaugeIcon />}
          label="Monthly token budget"
          before="2,000,000"
          after="5,000,000"
          share={{ before: 0.4, after: 1 }}
        />
        <ChangeRow icon={<CpuIcon />} label="Model" before="Sonnet 5.5" after="Opus 5.5" />
      </ChatCardStage>
    </ChatCard>
  ),
}

export const Connection: Story = {
  args: { label: 'Connection', children: null },
  render: () => (
    <ChatCard label="Connection">
      <ChatCardHead title="Connect Salesforce" onDismiss={noop} />
      <PairStage
        left={<PairNode mark={<AgentAvatar seed="invoices" size={28} />} title="Invoice lookup" />}
        link={<Link2Icon />}
        right={
          <PairNode
            end
            mark={<LogoOrMonogram name="Salesforce" seed="sf" size={28} />}
            title="Salesforce"
            sub="Not connected"
          />
        }
      />
    </ChatCard>
  ),
}

export const Dismissed: Story = {
  args: { label: 'Dismissed', children: null },
  render: () => (
    <ChatFold
      summary={
        <>
          <LogoOrMonogram name="Salesforce" seed="sf" size={18} />
          <span>Salesforce: Not connected</span>
        </>
      }
    >
      <ChatCard label="Connection">
        <ChatCardHead title="Connect Salesforce" />
        <PairStage
          left={
            <PairNode mark={<AgentAvatar seed="invoices" size={28} />} title="Invoice lookup" />
          }
          link={<Link2Icon />}
          right={
            <PairNode
              end
              mark={<LogoOrMonogram name="Salesforce" seed="sf" size={28} />}
              title="Salesforce"
              sub="Not connected"
            />
          }
        />
      </ChatCard>
    </ChatFold>
  ),
}

export const Notes: Story = {
  args: { label: 'Notes', children: null },
  render: () => (
    <div style={{ display: 'grid', gap: 4 }}>
      <MarginNote
        mark={<MarkBadge mark={<AgentAvatar seed="digest" size={24} />} badge={<BrainIcon />} />}
        label="Remembered about you"
        settled
        reveal
        actions={<ButtonInline color="link">Undo</ButtonInline>}
      >
        <span>
          <ChangedWords
            before="Prefers weekly summaries"
            after="Prefers summaries on Monday mornings, under 10 bullets"
          />
        </span>
      </MarginNote>
      <MarginNote
        mark={<MarkBadge mark={<AgentAvatar seed="digest" size={24} />} badge={<RepeatIcon />} />}
        label="New standing instruction"
        settled
        reveal
      >
        <span>Show amounts in CZK, rounded to thousands</span>
      </MarginNote>
    </div>
  ),
}

export const Chain: Story = {
  args: { label: 'Chain', children: null },
  render: () => (
    <ChatCard label="Handed-off work">
      <ChatCardHead title="Handed on" sub="3 agents" />
      <ChatCardStage>
        <AgentSteps
          steps={[
            { id: 'watch', name: 'Pipeline Watch', state: 'done' },
            { id: 'desk', name: 'Deal Desk', state: 'current', caption: 'Working on it' },
            { id: 'finance', name: 'Finance Desk', state: 'next' },
          ]}
        />
      </ChatCardStage>
    </ChatCard>
  ),
}

export const Folded: Story = {
  args: { label: 'Folded', children: null },
  render: () => (
    <ChatFold
      summary={
        <>
          <AgentAvatar seed="digest" size={18} />
          <span>Weekly pipeline digest changed a schedule · Monday digest</span>
        </>
      }
    >
      <ChatCard label="Schedule change Monday digest">
        <ChatCardHead
          mark={<AgentAvatar seed="digest" size={28} />}
          title="Weekly pipeline digest changed a schedule"
          sub="Monday digest"
        />
        <ChatCardActions>
          <ButtonInline color="link" onClick={noop}>
            Undo
          </ButtonInline>
        </ChatCardActions>
      </ChatCard>
    </ChatFold>
  ),
}
