import type { Meta, StoryObj } from '@storybook/react-vite'
import type { AgentIndexRow } from '../agents-list/model'
import { NeedsYouCard, TasksCard, TodayCard } from './YourDay'
import type { TodayRun } from './model'
import { AGNES_SOURCE, type DayGroup, type DayItem, type DaySource } from './dayModel'

const NOW = new Date(2026, 9, 21, 9, 10)
const at = (hour: number, minute = 0, day = 21) =>
  new Date(2026, 9, day, hour, minute).toISOString()

const CALENDAR: DaySource = {
  id: 'google_calendar',
  name: 'Google Calendar',
  slug: 'google-calendar',
  hasIcon: true,
  connectHref: '#connect-calendar',
}

const LINEAR: DaySource = {
  id: 'linear',
  name: 'Linear',
  slug: 'linear',
  hasIcon: true,
  connectHref: '#connect-linear',
}

const agent = (id: string, name: string, over: Partial<AgentIndexRow> = {}) =>
  ({
    id,
    name,
    slug: id,
    status: 'ready',
    is_default: false,
    mine: true,
    asking: 0,
    attention: 1,
    failed: false,
    stuck: false,
    running: false,
    ownership: { kind: 'own', owner_active: true },
    ...over,
  }) as AgentIndexRow

const MEETINGS: DayItem[] = [
  {
    kind: 'meeting',
    id: 'm1',
    start: at(9, 30),
    end: at(10),
    title: 'Pipeline review',
    context: 'Petra, Tomáš and 4 others · Meet',
    join: { label: 'Join', href: '#join' },
    action: { label: 'Open', href: '#event' },
    source: CALENDAR,
  },
  {
    kind: 'meeting',
    id: 'm2',
    start: at(11),
    end: at(11, 45),
    title: 'Northwind renewal call',
    context: 'Jana Horká, Northwind · Room Brno 2',
    action: { label: 'Open', href: '#event' },
    source: CALENDAR,
  },
  {
    kind: 'meeting',
    id: 'm3',
    start: at(15, 30),
    end: at(16),
    title: 'Q4 close sync',
    context: 'Finance team · Meet',
    join: { label: 'Join', href: '#join' },
    action: { label: 'Open', href: '#event' },
    source: CALENDAR,
  },
]

const TASKS: DayItem[] = [
  {
    kind: 'task',
    id: 't1',
    status: 'in_progress',
    stage: 'in_progress',
    title: 'Reconcile EMEA invoices for September',
    due: at(17),
    project: 'Finance ops',
    action: { label: 'Open', href: '#task' },
    source: LINEAR,
  },
  {
    kind: 'task',
    id: 't2',
    status: 'blocked',
    stage: 'blocked',
    title: 'Approve the new churn dashboard',
    due: at(12, 0, 20),
    project: 'Customer success',
    context: 'Waiting on data access',
    action: { label: 'Open', href: '#task' },
    source: LINEAR,
  },
  {
    kind: 'task',
    id: 't3',
    status: 'todo',
    stage: 'todo',
    title: 'Write the Q4 forecast notes',
    due: at(12, 0, 23),
    project: 'Planning',
    action: { label: 'Open', href: '#task' },
    source: LINEAR,
  },
]

const AGENT_ITEMS: DayItem[] = [
  {
    kind: 'agent',
    id: 'a1',
    at: at(7),
    agent: agent('monthly-close', 'Monthly close checker', { asking: 1 }),
    title: 'Monthly close checker',
    context: 'Which period should I close, September or October?',
    action: { label: 'Answer', href: '#answer' },
    source: AGNES_SOURCE,
  },
  {
    kind: 'agent',
    id: 'a2',
    at: at(6, 15),
    agent: agent('churn', 'Churn early-warning', { failed: true }),
    title: 'Churn early-warning',
    context: 'Notion sign-in expired, so the CSM heads-up pages were not written.',
    action: { label: 'Reconnect', href: '#reconnect' },
    source: AGNES_SOURCE,
  },
]

const group = (
  kind: DayGroup['kind'],
  source: DaySource,
  state: DayGroup['state'],
  items: DayItem[] = [],
  error?: string,
): DayGroup => ({ kind, source, state, items, error })

const RUNS: TodayRun[] = [
  {
    key: 'r1',
    at: at(7),
    title: 'Morning variance scan',
    sub: 'Checked 14 entities.',
    state: 'done',
    href: '#r1',
  },
  {
    key: 'r2',
    at: at(9),
    title: 'Daily churn scan',
    sub: 'Notion sign-in expired.',
    state: 'failed',
    href: '#r2',
  },
  {
    key: 'r3',
    at: at(15, 30),
    title: 'Pipeline digest',
    sub: 'Working on it now',
    state: 'running',
    href: '#r3',
  },
  { key: 'r4', at: at(17), title: 'Weekly digest', sub: 'Mondays', state: 'next', href: '#r4' },
]

const meta = {
  title: 'Home/Your day',
  component: TodayCard,
  args: { now: NOW, onRetry: () => undefined, runs: RUNS, groups: [] },
  decorators: [
    (Story) => (
      <div style={{ maxWidth: 520 }}>
        <Story />
      </div>
    ),
  ],
} satisfies Meta<typeof TodayCard>

export default meta
type Story = StoryObj<typeof meta>

export const Today: Story = {
  args: { groups: [group('meeting', CALENDAR, 'ready', MEETINGS)] },
}

export const TodayNothingConnected: Story = {
  args: { groups: [group('meeting', CALENDAR, 'not-connected')] },
}

export const TodayQuiet: Story = { args: { runs: [] } }

export const TodayNothingOn: Story = { args: { runs: [], showRuns: false } }

export const Tasks: Story = {
  render: () => <TasksCard now={NOW} group={group('task', LINEAR, 'ready', TASKS)} />,
}

export const TasksQuiet: Story = {
  render: () => <TasksCard now={NOW} group={group('task', LINEAR, 'ready', [])} />,
}

export const TasksExpired: Story = {
  render: () => <TasksCard now={NOW} group={group('task', LINEAR, 'expired')} />,
}

export const TodayLoading: Story = { args: { runs: undefined } }

export const TodayFailed: Story = { args: { runs: null } }

export const NeedsYou: Story = {
  render: () => (
    <NeedsYouCard now={NOW} group={group('agent', AGNES_SOURCE, 'ready', AGENT_ITEMS)} />
  ),
}

export const NeedsYouQuiet: Story = {
  render: () => <NeedsYouCard now={NOW} group={group('agent', AGNES_SOURCE, 'ready', [])} />,
}

export const NeedsYouLoading: Story = {
  render: () => <NeedsYouCard now={NOW} group={group('agent', AGNES_SOURCE, 'loading')} />,
}
