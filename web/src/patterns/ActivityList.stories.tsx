import type { Meta, StoryObj } from '@storybook/react-vite'
import { useState } from 'react'
import { ActivityList, activityText, type ActivityItem } from './ActivityList'
import type { StatusTone } from './statusWords'

const meta = {
  title: 'Patterns/ActivityList',
  component: ActivityList,
  parameters: { layout: 'padded' },
  args: { label: 'Runs', items: [], search: { bounded: 'A story fixture.' } },
} satisfies Meta<typeof ActivityList>

export default meta
type Story = StoryObj<typeof meta>

export const TableWithTag: Story = {
  args: {
    label: 'Runs',
    layout: 'table',
    items: [
      { id: 'r1', tone: 'ready', title: 'Live run', when: 'Today 09:12', onOpen: () => {} },
      {
        id: 'r2',
        tone: 'ready',
        title: 'Test run',
        tag: 'Test',
        when: 'Yesterday',
        onOpen: () => {},
      },
    ],
  },
}

export const TableWithParties: Story = {
  args: {
    label: 'Handoffs',
    layout: 'table',
    columns: ['From', 'To', 'What changed hands', 'State', 'At'],
    items: [
      {
        id: 'p1',
        tone: 'needs-you',
        title: 'body, risk_count',
        context: 'Draft the update → Check the update',
        parties: { from: { name: 'Status writer' }, to: { name: 'You' } },
        outcome: 'Needs you',
        outcomeTone: 'needs-you',
        when: '4:31 PM',
        onToggle: () => {},
      },
      {
        id: 'p3',
        tone: 'waiting',
        title: 'Review the large invoice',
        context: 'Start → Review the large invoice',
        parties: { from: { name: 'You' }, to: { name: 'Bo Lindqvist' } },
        outcome: 'Waiting',
        outcomeTone: 'waiting',
        outcomeGlyph: true,
        when: '4:29 PM',
        onToggle: () => {},
      },
      {
        id: 'p2',
        tone: 'stopped',
        title: 'Starts when someone runs it',
        context: 'Start → Draft the update',
        parties: { from: { name: 'You' }, to: { name: 'Status writer' } },
        when: '4:30 PM',
        onToggle: () => {},
      },
    ],
  },
}

export const Runs: Story = {
  parameters: {
    docs: {
      description: {
        story:
          'Runs: the whole row opens the run; a problem is a shape before the run, the time sits on the right edge.',
      },
    },
  },
  args: {
    label: 'Runs of Monthly close checker',
    items: [
      {
        id: 'r1',
        tone: 'running',
        title: 'Running for 12 min',
        context: 'From a chat',
        when: 'Today 09:12',
        onOpen: () => {},
      },
      {
        id: 'r2',
        tone: 'failed',
        title: 'Failed',
        context: 'Close-day ledger check',
        when: 'Yesterday',
        onOpen: () => {},
      },
      {
        id: 'r3',
        tone: 'ready',
        title: 'Done',
        context: 'Close-day ledger check',
        detail: 'Found 3 unreconciled lines in DE and FR and drafted the note.',
        when: 'Sep 1',
        onOpen: () => {},
      },
    ],
  },
  render: (args) => (
    <div style={{ maxWidth: 640 }}>
      <ActivityList {...args} />
    </div>
  ),
}

export const Schedules: Story = {
  parameters: {
    docs: {
      description: {
        story:
          'Schedules: words for the cadence (the raw expression only on hover), the next run, one button and a ⋯ menu.',
      },
    },
  },
  args: {
    label: 'Schedules of Monthly close checker',
    items: [
      {
        id: 's1',
        tone: 'ready',
        title: 'Close-day ledger check',
        context: 'Monthly on the 1st at 08:00',
        contextHint: 'cron 0 6 1 * *',
        when: 'Next Nov 1',
        actions: [{ label: 'Run now', onClick: () => {} }],
        menu: [
          { label: 'Pause', onSelect: () => {} },
          { label: 'Edit schedule', href: '#' },
        ],
      },
      {
        id: 's2',
        tone: 'stopped',
        title: 'Quarter-end recheck',
        context: 'Every 3 months on the 2nd at 07:00',
        when: 'Paused',
        actions: [{ label: 'Resume', onClick: () => {} }],
        menu: [{ label: 'Edit schedule', href: '#' }],
      },
    ],
  },
  render: (args) => (
    <div style={{ maxWidth: 640 }}>
      <ActivityList {...args} />
    </div>
  ),
}

const ledger: ActivityItem = {
  id: 's1',
  tone: 'failed',
  title: 'Close-day ledger check',
  context: 'Monthly on the 1st at 08:00',
  contextHint: 'cron 0 6 1 * *',
  outcome: <b>Failed 3×</b>,
  outcomeDetail: 'yesterday',
  when: 'Nov 1, 08:00',
  quietActions: true,
  actions: [{ label: 'Run now', onClick: () => {} }],
  menu: [
    { label: 'Run now', onSelect: () => {} },
    { label: 'Pause', onSelect: () => {} },
    { label: 'Edit schedule', href: '#' },
  ],
  onToggle: () => {},
}

const accruals: ActivityItem = {
  id: 's2',
  tone: 'needs-you',
  title: 'Friday accruals digest with a name long enough to wrap in a narrow pane',
  context: 'Every Friday at 17:00',
  outcome: <b>Asked you something</b>,
  outcomeDetail: '17 h ago',
  when: 'Fri, 17:00',
  quietActions: true,
  actions: [{ label: 'Run now', onClick: () => {} }],
  menu: [{ label: 'Pause', onSelect: () => {} }],
  onToggle: () => {},
}

const quarterEnd: ActivityItem = {
  id: 's3',
  tone: 'stopped',
  title: 'Quarter-end recheck',
  context: 'Every 3 months on the 2nd at 07:00',
  outcome: 'Never ran',
  when: 'Paused',
  menu: [
    { label: 'Resume', onSelect: () => {} },
    { label: 'Edit schedule', href: '#' },
  ],
}

const scheduleRows = [ledger, accruals, quarterEnd]

export const Table: Story = {
  parameters: {
    docs: {
      description: {
        story:
          'A table, for things that repeat with the same fields (schedules): fixed columns under headers, Run now on hover and in ⋯. The last run is two unbreakable parts, what happened and when (`outcome`, `outcomeDetail`), led by the status mark of that outcome (`outcomeTone`, else `tone`), which is nothing once a run is done; the time drops under it only when the column cannot hold both, and the table never runs past its section. Below 600px of container the last and next run move under the name, which keeps its own line.',
      },
    },
  },
  args: {
    label: 'Schedules of Monthly close checker',
    layout: 'table',
    columns: ['Schedule', 'Last run', 'Next run'],
    items: scheduleRows,
  },
  render: (args) => (
    <div style={{ display: 'grid', gap: 32 }}>
      <div style={{ maxWidth: 820 }}>
        <ActivityList {...args} />
      </div>
      <div style={{ maxWidth: 420 }}>
        <ActivityList {...args} />
      </div>
    </div>
  ),
}

export const TableWithOpenRow: Story = {
  parameters: {
    docs: {
      description: {
        story:
          'An open schedule: the row and its last runs read as one block, each run on one line in the compact layout, repeated failures grouped.',
      },
    },
  },
  args: {
    label: 'Schedules of Monthly close checker',
    layout: 'table',
    columns: ['Schedule', 'Last run', 'Next run'],
    items: [
      {
        ...ledger,
        open: true,
        panel: (
          <ActivityList
            search={{ bounded: 'A story fixture.' }}
            label="Latest runs of Close-day ledger check"
            layout="compact"
            items={[
              {
                id: 'r1',
                tone: 'failed',
                title: 'Failed 3×',
                detail: "couldn't reach Keboola",
                when: 'Oct 7 – Oct 9',
                onOpen: () => {},
              },
              {
                id: 'r2',
                tone: 'ready',
                title: 'Done',
                detail: 'found 3 unreconciled lines',
                when: 'Oct 1',
                onOpen: () => {},
              },
            ]}
          />
        ),
      } as ActivityItem,
      accruals,
      quarterEnd,
    ],
  },
  render: (args) => (
    <div style={{ maxWidth: 820 }}>
      <ActivityList {...args} />
    </div>
  ),
}

export const TableCurrentRow: Story = {
  parameters: {
    docs: {
      description: {
        story:
          'The schedule someone came for (opened from the Scheduled view) is highlighted. Open or not, it is one rounded block with one background: the row and its runs never show a seam.',
      },
    },
  },
  args: {
    label: 'Schedules of Monthly close checker',
    layout: 'table',
    columns: ['Schedule', 'Last run', 'Next run'],
    items: [
      {
        ...ledger,
        open: true,
        current: true,
        panel: (
          <ActivityList
            search={{ bounded: 'A story fixture.' }}
            label="Latest runs of Close-day ledger check"
            layout="compact"
            items={[
              {
                id: 'r1',
                tone: 'failed',
                title: 'Failed 3×',
                detail: "couldn't reach Keboola",
                when: 'Oct 7 – Oct 9',
                onOpen: () => {},
              },
            ]}
          />
        ),
      } as ActivityItem,
      accruals,
    ],
  },
  render: (args) => (
    <div style={{ display: 'grid', gap: 24, maxWidth: 820 }}>
      <ActivityList {...args} />
      <ActivityList
        search={{ bounded: 'A story fixture.' }}
        label="Schedules, current row closed"
        layout="table"
        columns={['Schedule', 'Last run', 'Next run']}
        items={[{ ...ledger, current: true } as ActivityItem, accruals]}
      />
    </div>
  ),
}

export const TableRowsThatOpen: Story = {
  parameters: {
    docs: {
      description: {
        story:
          'A table row that opens a record (a run) may still carry its own actions and ⋯ menu: they sit beside the row button, never inside it.',
      },
    },
  },
  args: {
    label: 'Runs of Monthly close checker',
    layout: 'table',
    columns: ['Run', 'Result', 'Started'],
    items: [
      {
        id: 'run1',
        tone: 'ready',
        title: 'Test run',
        context: 'Started by Dana',
        outcome: 'Done',
        when: 'Oct 9, 08:00',
        onOpen: () => {},
        menu: [{ label: 'Replay as test run', onSelect: () => {} }],
      },
      {
        id: 'run2',
        tone: 'failed',
        title: 'Live run',
        context: 'Webhook',
        outcome: <b>Failed</b>,
        when: 'Oct 8, 17:00',
        onOpen: () => {},
        menu: [{ label: 'Replay as test run', onSelect: () => {} }],
      },
    ],
  },
  render: (args) => (
    <div style={{ maxWidth: 820 }}>
      <ActivityList {...args} />
    </div>
  ),
}

export const Compact: Story = {
  parameters: {
    docs: {
      description: {
        story: "Compact: one line per item, what happened then why (a schedule's latest runs).",
      },
    },
  },
  args: {
    label: 'Latest runs of Close-day ledger check',
    layout: 'compact',
    items: [
      {
        id: 'c1',
        tone: 'running',
        title: 'Running',
        detail: 'started 4 min ago',
        when: 'Today 09:12',
        onOpen: () => {},
      },
      {
        id: 'c2',
        tone: 'failed',
        title: 'Failed 2×',
        detail: 'stopped at its spending limit',
        when: 'Oct 8 – Oct 9',
        onOpen: () => {},
      },
      {
        id: 'c3',
        tone: 'ready',
        title: 'Done',
        detail: 'found 3 unreconciled lines in DE and FR',
        when: 'Oct 1',
        onOpen: () => {},
      },
    ],
  },
  render: (args) => (
    <div style={{ maxWidth: 560 }}>
      <ActivityList {...args} />
    </div>
  ),
}

interface DemoRun {
  id: string
  status: StatusTone
  label?: string
  headline: string
  reason?: string
  schedule: string
  at: string
  fold?: string
}

const FEED_NOW = new Date(2026, 9, 15, 14, 0)
const ago = (days: number, hour: number, minute = 0) =>
  new Date(2026, 9, 15 - days, hour, minute).toISOString()

const CRM_REASON = 'Could not reach the CRM connection'

const DEMO_RUNS: DemoRun[] = [
  {
    id: 'r1',
    status: 'running',
    headline: 'Reconciling the October ledger',
    schedule: 'Morning check',
    at: ago(0, 13, 40),
  },
  {
    id: 'r2',
    status: 'needs-you',
    headline: 'Which entity should the 4,200 EUR refund go to?',
    schedule: 'Morning check',
    at: ago(0, 8, 2),
  },
  {
    id: 'r3',
    status: 'found',
    label: 'Found something',
    headline: 'Three renewals slipped to next quarter',
    schedule: 'Weekly digest',
    at: ago(1, 17, 30),
  },
  {
    id: 'r4',
    status: 'nothing-new',
    headline: 'Nothing new',
    schedule: 'Morning check',
    at: ago(1, 8, 1),
  },
  {
    id: 'r5',
    status: 'failed',
    headline: CRM_REASON,
    reason: CRM_REASON,
    schedule: 'Morning check',
    at: ago(2, 8, 3),
    fold: CRM_REASON,
  },
  {
    id: 'r6',
    status: 'failed',
    headline: CRM_REASON,
    reason: CRM_REASON,
    schedule: 'Morning check',
    at: ago(3, 8, 2),
    fold: CRM_REASON,
  },
  {
    id: 'r7',
    status: 'failed',
    headline: CRM_REASON,
    reason: CRM_REASON,
    schedule: 'Morning check',
    at: ago(4, 8, 2),
    fold: CRM_REASON,
  },
  {
    id: 'r8',
    status: 'stopped',
    headline: 'Stopped',
    schedule: 'Weekly digest',
    at: ago(9, 17, 30),
  },
  {
    id: 'r9',
    status: 'found',
    headline: 'Churn is up in the mid-market segment',
    schedule: 'Weekly digest',
    at: ago(24, 17, 30),
  },
]

function Feed({
  runs = DEMO_RUNS,
  tags = true,
  loading,
}: {
  runs?: DemoRun[]
  tags?: boolean
  loading?: boolean
}) {
  const [selectedId, setSelectedId] = useState<string | null>('r2')
  return (
    <div style={{ maxWidth: 380, height: 520, overflowY: 'auto', padding: '0 8px' }}>
      <ActivityList
        search={{ bounded: 'A story fixture.' }}
        layout="feed"
        label="Runs"
        items={runs}
        now={FEED_NOW}
        loading={loading}
        loadingMessage="Loading runs…"
        emptyMessage="No runs yet."
        id={(run) => run.id}
        moment={(run) => run.at}
        status={(run) => ({ tone: run.status, label: run.label })}
        title={(run) => run.headline}
        sub={(run) => run.reason}
        tag={tags ? (run) => run.schedule : undefined}
        foldKey={(run) => run.fold}
        selectedId={selectedId}
        onActivate={(run) => setSelectedId(run.id)}
      />
    </div>
  )
}

export const Feed_: Story = {
  name: 'Feed',
  parameters: {
    docs: {
      description: {
        story:
          'Runs and events by period, newest first. Consecutive identical failures fold into one row; open it to see each one with its status and day. Click or Enter selects; ↑ and ↓ move focus.',
      },
    },
  },
  render: () => <Feed />,
}

export const FeedOneSchedule: Story = {
  parameters: {
    docs: {
      description: {
        story: 'With one schedule there is nothing to tell apart, so the rows carry no tag.',
      },
    },
  },
  render: () => <Feed tags={false} />,
}

export const FeedEmpty: Story = { render: () => <Feed runs={[]} /> }

export const FeedLoading: Story = { render: () => <Feed loading /> }

const FEED_RULES: [string, string][] = [
  [
    'A feed is a list of things that happened',
    'Runs and events newest first under sticky period headers (Today, Yesterday, This week, Last week, months).',
  ],
  [
    'Times come from the moment formatter',
    'The row shows 8:02 AM today and yesterday, Mon 8:02 AM this and last week, Oct 7 beyond. Never format a time in a feature.',
  ],
  [
    'Repeats fold',
    'The same failure in a row is one danger row: "Failed 3\u00d7 since Tue", the reason beneath, a chevron. Opened, each run shows its status word and day.',
  ],
  [
    'One row, one meaning',
    'A status mark, a title of two lines at most, an optional schedule tag, the time on the right.',
  ],
  [
    'It is a listbox',
    'One Tab stop, \u2191 and \u2193 move focus, Enter or click activates. The selected row is highlighted.',
  ],
]

export const Rules: Story = {
  parameters: { sheet: true },
  render: () => (
    <ol style={{ maxWidth: 640 }}>
      {FEED_RULES.map(([name, text]) => (
        <li key={name}>
          <b>{name}.</b> {text}
        </li>
      ))}
    </ol>
  ),
}

export const WithQuickFilter: Story = {
  args: {
    label: 'Runs',
    layout: 'table',
    columns: ['Run', 'Result', 'When'],
    items: Array.from({ length: 9 }, (_, i) => ({
      id: `q${i}`,
      tone: i % 3 === 0 ? 'failed' : 'ready',
      title: `Nightly sync ${i + 1}`,
      outcome: i % 3 === 0 ? 'Failed' : 'Nothing new',
      when: `${i + 1} days ago`,
    })),
    search: { text: activityText, noun: { one: 'run', other: 'runs' } },
  },
}
