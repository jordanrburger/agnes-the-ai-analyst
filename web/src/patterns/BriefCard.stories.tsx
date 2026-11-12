import type { Meta, StoryObj } from '@storybook/react-vite'
import { BriefCard } from './BriefCard'

const meta = {
  title: 'Patterns/BriefCard',
  component: BriefCard,
  args: {
    title: 'Since you were last here',
    meta: 'Yesterday, 18:40',
    onDismiss: () => undefined,
    items: [
      { id: 'agents', kind: 'agent', text: '4 agents finished, 1 failed', href: '#', tone: 'bad' },
      {
        id: 'outcome',
        kind: 'agent',
        text: 'Weekly revenue: Revenue grew 12% to €1.2M',
        href: '#',
      },
      { id: 'number', kind: 'metric', text: 'pipeline up 30%', href: '#numbers', tone: 'good' },
      { id: 'shared', kind: 'doc', text: 'Dana shared Q3 board deck with you', href: '#' },
      { id: 'needs', kind: 'flag', text: '3 things need you', href: '#needs', tone: 'bad' },
    ],
  },
} satisfies Meta<typeof BriefCard>

export default meta
type Story = StoryObj<typeof meta>

export const FullMorning: Story = {}

export const QuietNight: Story = {
  args: {
    items: [{ id: 'agents', kind: 'agent', text: '2 agents finished', href: '#', tone: 'good' }],
  },
}
