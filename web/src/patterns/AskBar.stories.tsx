import type { Meta, StoryObj } from '@storybook/react-vite'
import { AskBar, AskPrompts } from './AskBar'

const meta = {
  title: 'Patterns/AskBar',
  component: AskBar,
  args: {
    label: 'Ask Agnes',
    placeholder: 'Ask Agnes anything…',
    value: '',
    onChange: () => undefined,
    onSend: () => undefined,
    suggestions: [
      {
        id: 'a',
        label: 'Which 4 invoices went overdue, and who owns them?',
        reason: 'From Daily overdue invoices',
        tone: 'good',
      },
      {
        id: 'b',
        label: 'Why is pipeline coverage down to 3.1×?',
        reason: 'Your number · Pipeline coverage',
        tone: 'violet',
      },
      { id: 'c', label: 'Summarize a document', reason: 'Suggested' },
    ],
  },
} satisfies Meta<typeof AskBar>

export default meta
type Story = StoryObj<typeof meta>

export const Empty: Story = {}

export const Typed: Story = { args: { value: 'How did SG&A compare to plan last month?' } }

export const Asking: Story = {
  args: { value: 'How did SG&A compare to plan last month?', asking: true },
}

export const LoadingSuggestions: Story = { args: { suggestionsLoading: 3 } }

export const PromptCardsAlone: Story = {
  render: (args) => (
    <AskPrompts suggestions={(args.suggestions ?? []).slice(0, 2)} onPick={() => undefined} />
  ),
}
