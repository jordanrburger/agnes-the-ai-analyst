import type { Meta, StoryObj } from '@storybook/react-vite'
import { CollapsibleList, type CollapsibleListItem } from './CollapsibleList'
import { SectionCard } from './SectionCard'

const RELEASES: CollapsibleListItem[] = [
  {
    id: '1.4.0',
    summary: '1.4.0 — Incremental pull for large tables',
    detail: 'agnes pull now downloads only the parquet files whose checksum changed.',
  },
  {
    id: '1.3.2',
    summary: '1.3.2 — Fixes a stale token warning after a re-login',
    detail: 'The status line no longer reports an expired token once a new one is saved.',
  },
  {
    id: '1.3.1',
    summary: '1.3.1 — Faster catalog search',
    detail: 'Search results now arrive in one request instead of one per data source.',
  },
  { id: '1.3.0', summary: '1.3.0 — Snapshots for remote tables' },
  {
    id: '1.2.0',
    summary: '1.2.0 — Data packages replace per-table grants in the manifest',
    detail: 'Admins grant a data package to a group; its tables land in every member’s pull.',
  },
  { id: '1.1.0', summary: '1.1.0 — Session upload on exit' },
  {
    id: '1.0.0',
    summary: '1.0.0 — First stable release',
    detail: 'The CLI, the server API and the extract contract are now versioned together.',
  },
]

const meta = {
  title: 'Patterns/CollapsibleList',
  component: CollapsibleList,
  args: {
    label: 'Releases',
    items: RELEASES,
    initialCount: 3,
    search: { bounded: 'A story fixture.' },
  },
} satisfies Meta<typeof CollapsibleList>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = {}

export const AllVisible: Story = {
  args: { items: RELEASES.slice(0, 3) },
}

export const OneStartsOpen: Story = {
  args: {
    items: RELEASES.slice(0, 3).map((item, index) => ({ ...item, defaultOpen: index === 1 })),
  },
}

export const SummariesOnly: Story = {
  args: {
    label: 'Tables',
    items: ['orders', 'customers', 'invoices', 'refunds', 'shipments', 'returns'].map((name) => ({
      id: name,
      summary: name,
    })),
  },
}

export const LongSummaryTruncates: Story = {
  args: {
    items: [
      {
        id: 'long',
        summary:
          'A release whose one-line summary is much longer than the column it sits in, so it ends in an ellipsis instead of wrapping',
        detail:
          'The full text is still here in the detail, and screen readers read the whole summary.',
      },
    ],
  },
}

export const InSectionCard: Story = {
  render: (args) => (
    <SectionCard id="releases" title="Releases">
      <CollapsibleList {...args} />
    </SectionCard>
  ),
}

export const WithGroupHeadings: Story = {
  args: {
    label: 'Changes in 1.4.0',
    initialCount: 5,
    items: [
      { id: 'a', group: 'Added', summary: 'Incremental pull for large tables' },
      {
        id: 'b',
        group: 'Added',
        summary: 'Snapshots for remote tables',
        detail: 'Filtered subsets.',
      },
      { id: 'c', group: 'Fixed', summary: 'A stale token warning after a re-login' },
      { id: 'd', group: 'Fixed', summary: 'Catalog search ordering' },
      { id: 'e', group: 'Removed', summary: 'The per-table grant column' },
    ],
  },
}

export const Wrapping: Story = {
  args: {
    wrap: true,
    items: [
      {
        id: 'a',
        summary:
          'Amounts are in the deal currency. Join to fx_rate on close_date before summing across regions, or totals mix currencies.',
      },
      { id: 'b', summary: 'Stage Closed Lost includes duplicates merged by sales ops.' },
    ],
  },
}

export const WithQuickFilter: Story = {
  args: {
    initialCount: 3,
    items: Array.from({ length: 9 }, (_, i) => ({
      id: `1.${i}.0`,
      summary: `1.${i}.0 — Release ${i}`,
    })),
    search: { text: (item) => String(item.summary), noun: { one: 'release', other: 'releases' } },
  },
}
