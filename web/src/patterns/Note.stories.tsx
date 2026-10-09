import type { Meta, StoryObj } from '@storybook/react-vite'
import { Note } from './Note'

const meta = {
  title: 'Patterns/Note',
  component: Note,
  args: {
    tone: 'neutral',
    children: 'This data package is shared with 3 groups.',
  },
} satisfies Meta<typeof Note>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = {}

export const Warn: Story = {
  args: {
    tone: 'warn',
    children: 'Marketing analytics has not synced for 3 days. Analysts see stale data.',
  },
}

export const WarnWithPrimaryAction: Story = {
  args: {
    tone: 'warn',
    children: 'This package has no tables yet, so granting it gives analysts nothing.',
    action: { label: 'Add tables', href: '#add-tables', variant: 'primary' },
  },
}

export const NeutralWithSecondaryAction: Story = {
  args: {
    children: 'You are viewing an archived version of Finance ledger.',
    action: { label: 'Back to current version', href: '#current', variant: 'secondary' },
  },
}

export const WarnWithButtonAction: Story = {
  args: {
    tone: 'warn',
    children: '3 requests to share an agent are waiting for you.',
    action: { label: 'Show only these', onClick: () => {}, variant: 'primary' },
  },
}

export const WarnWithHeading: Story = {
  args: {
    tone: 'warn',
    heading: 'Watch out for',
    children: 'Amounts are in the deal currency. Convert before summing across regions.',
  },
}
