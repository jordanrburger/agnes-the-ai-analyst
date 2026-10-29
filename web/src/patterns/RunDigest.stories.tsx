import { Button } from '@keboola/design'
import type { Meta, StoryObj } from '@storybook/react-vite'
import { RunDigest } from './RunDigest'

const meta = {
  title: 'Patterns/RunDigest',
  component: RunDigest,
  args: {
    title: 'Today',
    counts: [
      { key: 'finished', count: 6, label: 'finished' },
      { key: 'failed', count: 1, label: 'failed', tone: 'failed' },
      { key: 'running', count: 1, label: 'running', tone: 'running' },
      { key: 'waiting', count: 1, label: 'waiting on you', tone: 'needs-you' },
    ],
    items: [
      {
        key: 'r1',
        title: 'Pipeline watcher',
        detail: 'Salesforce sign-in expired',
        tone: 'failed',
        href: '#',
        action: (
          <Button variant="secondary" size="small">
            Sign in again
          </Button>
        ),
      },
      {
        key: 'r2',
        title: 'Churn digest',
        detail: 'Wants to post to #revenue',
        tone: 'needs-you',
        href: '#',
        action: (
          <Button variant="secondary" size="small">
            Allow tool
          </Button>
        ),
      },
      { key: 'r3', title: 'Weekly KPIs', detail: 'Running', tone: 'running', href: '#' },
      {
        key: 'r4',
        title: 'Renewals radar',
        detail: '3 renewals at risk this month',
        tone: 'ready',
        href: '#',
      },
    ],
  },
} satisfies Meta<typeof RunDigest>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = {}

export const Quiet: Story = {
  args: {
    counts: [{ key: 'finished', count: 4, label: 'finished' }],
    items: [
      { key: 'r1', title: 'Weekly KPIs', detail: 'Revenue up 4%', tone: 'ready', href: '#' },
      { key: 'r2', title: 'Renewals radar', detail: 'Nothing new', tone: 'ready', href: '#' },
    ],
  },
}

export const NothingYet: Story = {
  args: { counts: [], items: [], empty: 'Your agents have not run yet today.' },
}
