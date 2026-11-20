import type { Meta, StoryObj } from '@storybook/react-vite'
import { OrgChartFocus, type OrgChartFocusCard } from './OrgChartFocus'

function card(id: string, title: string, subtitle: string, extra = {}): OrgChartFocusCard {
  return { id, title, subtitle, href: '#', ...extra }
}

const meta = {
  title: 'Patterns/OrgChartFocus',
  component: OrgChartFocus,
  args: {
    label: 'Team',
    aboveLabel: 'Managers',
    above: [card('ava', 'Ava Novak', 'Head of Finance'), card('ben', 'Ben Král', 'Finance Lead')],
    focus: card('cleo', 'Cleo Dvořák', 'Senior Analyst', { note: '+ 4 reports' }),
    groups: [
      {
        id: 'reports',
        label: 'Direct reports',
        cards: [
          card('dan', 'Dan Marek', 'Analyst'),
          card('eva', 'Eva Horák', 'Analyst'),
          card('fix', 'Fixer', 'Accountable: Cleo Dvořák', { accent: true }),
        ],
      },
    ],
  },
} satisfies Meta<typeof OrgChartFocus>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = {}

export const NoReports: Story = {
  args: {
    groups: [
      { id: 'reports', label: 'Direct reports', cards: [], empty: 'Nobody reports to them.' },
    ],
  },
}
