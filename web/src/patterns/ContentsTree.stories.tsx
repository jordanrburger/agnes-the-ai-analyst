import type { Meta, StoryObj } from '@storybook/react-vite'
import { FileTextIcon, LayersIcon, StickyNoteIcon } from '@keboola/design/icons'
import { ContentsTree, type ContentsItem } from './ContentsTree'

const doc = <FileTextIcon aria-hidden size={14} />
const space = <LayersIcon aria-hidden size={14} />
const page = <StickyNoteIcon aria-hidden size={14} />

const handbook: ContentsItem[] = [
  {
    id: 'handbook',
    label: 'Finance handbook',
    icon: space,
    onPath: true,
    children: [
      { id: 'expenses', label: 'Expense policy 2026', icon: doc, href: '#', group: 'Policies' },
      { id: 'q3', label: 'Q3 2026 spend review', icon: doc, href: '#', group: 'Reviews' },
      {
        id: 'salaries',
        label: 'Salary bands 2026',
        group: 'Reviews',
        locked: { action: { label: 'Request access', href: '#' } },
      },
      {
        id: 'policies',
        label: 'Team policies',
        icon: space,
        href: '#',
        group: null,
        onPath: true,
        children: [
          {
            id: 'travel',
            label: 'Travel rules',
            icon: doc,
            current: true,
            group: null,
            children: [{ id: 'per-diem', label: 'Per diem rates', icon: page, href: '#' }],
          },
        ],
      },
    ],
  },
]

const meta = {
  title: 'Patterns/ContentsTree',
  component: ContentsTree,
  args: { label: 'Contents', items: handbook },
  decorators: [(Story) => <div style={{ width: 280 }}>{Story()}</div>],
} satisfies Meta<typeof ContentsTree>

export default meta
type Story = StoryObj<typeof meta>

export const Collapsed: Story = {
  args: { collapsed: true },
}

export const InASpace: Story = {
  args: { link: { label: 'Open map', onSelect: () => undefined } },
}

export const WithAnExternalLink: Story = {
  args: { link: { label: 'Open full map', href: '#', external: true } },
}

export const SeveralSpaces: Story = {
  args: {
    choices: {
      heading: 'In spaces',
      items: [
        { id: 'a', label: 'Finance handbook', href: '#' },
        { id: 'b', label: 'Team policies', href: '#' },
      ],
    },
    items: [
      {
        id: 'travel',
        label: 'Travel rules',
        icon: doc,
        current: true,
        children: [{ id: 'per-diem', label: 'Per diem rates', icon: page, href: '#' }],
      },
    ],
  },
}
