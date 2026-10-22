import type { Meta, StoryObj } from '@storybook/react-vite'
import { FactLine } from './FactLine'

const meta = {
  title: 'Patterns/FactLine',
  component: FactLine,
  args: {
    label: 'Today in one line',
    facts: [
      { id: 'needs', text: '3 things need you', href: '#needs' },
      { id: 'meeting', text: 'October close stand-up in 20 min', href: '#today' },
      { id: 'number', text: 'overdue receivables up 15%', href: '#numbers' },
    ],
  },
} satisfies Meta<typeof FactLine>

export default meta
type Story = StoryObj<typeof meta>

export const ThreeFacts: Story = {}

export const TwoFacts: Story = {
  args: {
    facts: [
      { id: 'number', text: 'pipeline up 30%', href: '#numbers' },
      { id: 'tasks', text: '2 overdue tasks', href: '#tasks' },
    ],
  },
}

export const OneFact: Story = {
  args: { facts: [{ id: 'needs', text: '1 thing needs you', href: '#needs' }] },
}
