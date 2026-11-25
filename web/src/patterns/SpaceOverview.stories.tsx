import type { Meta, StoryObj } from '@storybook/react-vite'
import { SpaceOverview, type SpaceOverviewGroup } from './SpaceOverview'

const groups: SpaceOverviewGroup[] = [
  {
    key: 'policies',
    label: 'Policies',
    items: [
      {
        id: 'a1',
        title: 'Expense policy 2026',
        summary: 'Receipts, approvals and limits.',
        href: '#',
      },
      { id: 'a2', title: 'Travel rules', summary: 'Flights, trains and per diem.', href: '#' },
      { id: 'a3', title: 'Team policies', href: '#' },
    ],
  },
  {
    key: 'reviews',
    label: 'Reviews',
    items: [{ id: 'a4', title: 'Q3 2026 spend review', summary: '6% under plan.', href: '#' }],
  },
]

const meta = {
  title: 'Patterns/SpaceOverview',
  component: SpaceOverview,
  args: {
    title: 'Finance handbook',
    summary: 'Everything the finance team agreed on for 2026.',
    layout: 'cards',
    groups,
    state: 'ready',
    search: { value: '', onChange: () => undefined },
  },
} satisfies Meta<typeof SpaceOverview>

export default meta
type Story = StoryObj<typeof meta>

export const Cards: Story = {}
export const Compact: Story = { args: { layout: 'compact' } }
export const List: Story = {
  args: { layout: 'list', notice: 'Some connected artifacts are unavailable.' },
}
export const NothingFound: Story = {
  args: { groups: [], state: 'nothing_found', search: { value: 'zzz', onChange: () => undefined } },
}
