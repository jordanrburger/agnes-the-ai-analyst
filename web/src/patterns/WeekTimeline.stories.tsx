import type { Meta, StoryObj } from '@storybook/react-vite'
import { WeekTimeline, WeekTimelinePicked, type WeekTimelineLane } from './WeekTimeline'

const mark = (color: string) => (
  <span
    style={{ width: 22, height: 22, borderRadius: 6, background: color, display: 'inline-block' }}
  />
)

const lanes: WeekTimelineLane[] = [
  {
    key: 'close',
    name: 'Monthly close checker',
    avatar: mark('#8b8fa3'),
    dots: [
      {
        key: 'c1',
        share: 0.04,
        mark: 'done',
        label: 'Mon, finished',
        hint: 'Mon 07:00 · Nothing unusual',
      },
      {
        key: 'c2',
        share: 0.33,
        mark: 'report',
        label: 'Wed, reported',
        hint: 'Wed 07:00 · EMEA is 4% under',
      },
      {
        key: 'c3',
        share: 0.49,
        mark: 'running',
        label: 'Thu, running',
        hint: 'Thu 13:10 · Running',
      },
      {
        key: 'c4',
        share: 0.62,
        mark: 'next',
        label: 'Fri, scheduled',
        hint: 'Fri 07:00 · Scheduled',
      },
    ],
  },
  {
    key: 'churn',
    name: 'Churn early-warning',
    avatar: mark('#d0427f'),
    dots: [
      {
        key: 'h1',
        share: 0.19,
        mark: 'report',
        label: 'Tue, reported',
        hint: 'Tue 07:15 · Northwind fell 38%',
      },
      {
        key: 'h2',
        share: 0.37,
        mark: 'needs',
        label: 'Wed, needs you',
        hint: 'Wed 15:00 · Notion sign-in expired',
      },
    ],
  },
]

const meta = {
  title: 'Patterns/WeekTimeline',
  component: WeekTimeline,
  args: {
    label: 'This week, your agents',
    facts: [
      { key: 'runs', label: 'runs this week', count: 6 },
      { key: 'reports', label: 'reports', count: 2 },
      { key: 'needs', label: 'run needs you', count: 1, alert: true },
    ],
    legend: [
      { mark: 'done', label: 'Finished' },
      { mark: 'report', label: 'Reported findings' },
      { mark: 'needs', label: 'Needs you' },
      { mark: 'running', label: 'Running now' },
      { mark: 'next', label: 'Scheduled' },
    ],
    today: 3,
    now: 0.5,
    lanes,
    picked: 'h2',
    onPick: () => {},
    footer: (
      <WeekTimelinePicked
        avatar={mark('#d0427f')}
        title="Notion sign-in expired, so the heads-up pages were not written."
        meta="Churn early-warning · Wed 15:00 · Needs you"
        action={<button type="button">See what happened</button>}
      />
    ),
  },
} satisfies Meta<typeof WeekTimeline>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = {}

export const LastWeek: Story = {
  args: { label: 'Last week, your agents', today: undefined, now: undefined },
}

export const Narrow: Story = {
  decorators: [
    (Story) => (
      <div style={{ width: 360 }}>
        <Story />
      </div>
    ),
  ],
}
