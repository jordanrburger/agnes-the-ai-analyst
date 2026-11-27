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
    action: { label: 'Add tables', href: '#add-tables' },
  },
}

export const NeutralWithSecondaryAction: Story = {
  args: {
    children: 'You are viewing an archived version of Finance ledger.',
    action: { label: 'Back to current version', href: '#current' },
  },
}

export const WarnWithButtonAction: Story = {
  args: {
    tone: 'warn',
    children: '3 requests to share an agent are waiting for you.',
    action: { label: 'Show only these', onClick: () => {} },
  },
}

export const CalmError: Story = {
  args: {
    tone: 'neutral',
    icon: 'danger',
    children: "Agnes needs a chat engine to answer, and an admin hasn't set one up yet.",
    details: {
      summary: 'Technical details',
      body: 'engine_error: engine turn failed: 503: kai_integration_not_configured',
    },
    actions: [{ label: 'Retry', onClick: () => {} }],
  },
}

export const WarnWithHeading: Story = {
  args: {
    tone: 'warn',
    heading: 'Watch out for',
    children: 'Amounts are in the deal currency. Convert before summing across regions.',
  },
}

export const DangerWithFixes: Story = {
  args: {
    tone: 'danger',
    heading: "Couldn't reach Keboola",
    children:
      'Close-day ledger check stopped yesterday at 21:04: the ledger table was not reachable.',
    actions: [
      { label: 'Reconnect Keboola', href: '#connections' },
      { label: 'Try again', onClick: () => {} },
      { label: 'See run', onClick: () => {} },
    ],
    onDismiss: () => {},
  },
}

export const WarnWithFixes: Story = {
  args: {
    tone: 'warn',
    heading: 'It asked you something',
    children: 'Monday pipeline digest, 17 hours ago: Which region should the digest cover?',
    actions: [
      { label: 'Answer', href: '/chat' },
      { label: 'Edit the prompt', href: '#edit' },
    ],
    onDismiss: () => {},
  },
}

export const ActionsOnEveryTone: Story = {
  parameters: {
    docs: {
      description: {
        story:
          "Every rule at once: on red, amber and grey the fix is the same white button, the rest quiet text in the tone's ink, Dismiss the × in the corner, and the words never share a row with buttons.",
      },
    },
  },
  render: () => (
    <div style={{ display: 'grid', gap: 12, maxWidth: 560 }}>
      <Note
        tone="danger"
        heading="Couldn't reach Keboola"
        actions={[
          { label: 'Reconnect Keboola', href: '#' },
          { label: 'Try again', onClick: () => {} },
        ]}
        onDismiss={() => {}}
      >
        The ledger table was not reachable.
      </Note>
      <Note
        tone="warn"
        heading="It asked you something"
        actions={[
          { label: 'Answer', href: '#' },
          { label: 'Edit the prompt', href: '#' },
        ]}
        onDismiss={() => {}}
      >
        Which region should the digest cover?
      </Note>
      <Note
        tone="neutral"
        heading="Its owner left"
        actions={[{ label: 'Hand it over', href: '#' }]}
      >
        Lea Moreau no longer has access, so it can't run or chat.
      </Note>
    </div>
  ),
}

export const WithItems: Story = {
  parameters: {
    docs: {
      description: {
        story:
          'Several problems on one record: one row each with its own fix and ×, failures before questions. A row keeps its title and detail on one line when they fit; the × shows on hover or focus (always on touch). The note takes the tint of its most severe row (red over amber); each row keeps its own icon.',
      },
    },
  },
  args: {
    heading: 'Needs you',
    children: undefined,
    dismissLabel: 'Dismiss',
    items: [
      {
        id: 'ledger',
        tone: 'danger',
        title: "Close-day ledger check couldn't reach Keboola",
        detail: 'Failed 3× since Oct 7 · next run goes ahead anyway',
        action: { label: 'Reconnect Keboola', href: '#connections' },
        onDismiss: () => {},
      },
      {
        id: 'accruals',
        tone: 'danger',
        title: 'Friday accruals digest stopped at its spending limit',
        detail: 'Yesterday at 21:04',
        action: { label: 'Try again', onClick: () => {} },
        secondary: { label: 'Open the run', href: '#run' },
        more: [{ label: 'Raise the limit', href: '#limits' }],
        onDismiss: () => {},
      },
      {
        id: 'digest',
        tone: 'warn',
        title: 'Monday pipeline digest asked you something',
        detail: '17 hours ago: Which region should the digest cover?',
        action: { label: 'Answer', href: '/chat' },
        onDismiss: () => {},
      },
    ],
  },
  render: (args) => (
    <div style={{ display: 'grid', gap: 24 }}>
      <div style={{ maxWidth: 720 }}>
        <Note {...args} />
      </div>
      <div style={{ maxWidth: 420, containerType: 'inline-size' }}>
        <Note {...args} />
      </div>
    </div>
  ),
}

export const WithItemsOneTone: Story = {
  parameters: {
    docs: {
      description: {
        story: 'Every row fails, so the note is red.',
      },
    },
  },
  args: {
    children: undefined,
    items: [
      {
        id: 'ledger',
        tone: 'danger',
        title: "Close-day ledger check couldn't reach Keboola",
        detail: 'Failed 3× since Oct 7 · next run goes ahead anyway',
        action: { label: 'Reconnect Keboola', href: '#connections' },
        onDismiss: () => {},
      },
      {
        id: 'accruals',
        tone: 'danger',
        title: 'Friday accruals digest stopped at its spending limit',
        detail: 'Yesterday at 21:04',
        action: { label: 'Try again', onClick: () => {} },
        onDismiss: () => {},
      },
    ],
  },
}
