import type { Meta, StoryObj } from '@storybook/react-vite'
import { SourceCard } from './SourceCard'

const meta = {
  title: 'Patterns/SourceCard',
  component: SourceCard,
  decorators: [
    (Story) => (
      <div className="index-cards">
        <div className="index-card">
          <Story />
        </div>
      </div>
    ),
  ],
  args: {
    name: 'Sales warehouse',
    href: '#',
    kind: 'Keboola',
    detail: 'connection.keboola.com · Sales · project 1234',
    status: 'ready',
    pipeline: [
      { label: 'Tables', value: '12 registered' },
      { label: 'Sync', value: '✓ 14 min ago' },
      { label: 'Feeds', value: '2 packages → 18 people' },
    ],
  },
} satisfies Meta<typeof SourceCard>

export default meta
type Story = StoryObj<typeof meta>

export const Healthy: Story = {}

export const ReachesNobody: Story = {
  args: {
    status: 'needs-you',
    reason: 'Reaches nobody',
    pipeline: [
      { label: 'Tables', value: '12 registered' },
      { label: 'Sync', value: '✓ 2 h ago' },
      { label: 'Feeds', value: 'No packages' },
    ],
    next: {
      text: '12 tables reach nobody yet. Bundle them into a data package and grant it to a group.',
      cta: 'Bundle into a data package',
      href: '#',
      verify: { label: 'Preview a Library', href: '#' },
    },
  },
}

export const NoTablesYet: Story = {
  args: {
    name: 'Marketing BigQuery',
    kind: 'BigQuery',
    status: 'needs-you',
    reason: 'No tables yet',
    pipeline: [
      { label: 'Tables', value: 'No tables yet' },
      { label: 'Cost guard', value: '5 GiB scan · 10 GiB materialize' },
    ],
    next: {
      text: 'Nothing is registered from this source.',
      cta: 'Add the first tables',
      href: '#',
    },
  },
}

export const Stalled: Story = {
  args: {
    name: 'Team documents',
    kind: 'SharePoint',
    status: 'stuck',
    reason: 'Stalled',
    pipeline: [
      { label: 'Indexed', value: '1,204 documents' },
      { label: 'Last run', value: 'Started 3 h ago', hint: 'No progress for 40 minutes' },
      { label: 'Shared with', value: 'Finance, Sales Ops' },
    ],
  },
}

export const CertificateExpired: Story = {
  args: {
    name: 'Team documents',
    kind: 'SharePoint',
    status: 'failed',
    reason: 'Certificate expired',
    pipeline: [
      { label: 'Indexed', value: '1,204 documents' },
      { label: 'Last run', value: 'Failed yesterday' },
      { label: 'Shared with', value: 'Finance, Sales Ops' },
    ],
    next: {
      text: 'The app certificate expired, so crawls stop.',
      cta: 'Upload a new certificate',
      href: '#',
    },
  },
}

export const Running: Story = {
  args: {
    status: 'running',
  },
}
