import { Button } from '@keboola/design'
import type { Meta, StoryObj } from '@storybook/react-vite'
import { CommentThread } from './CommentThread'

const meta = {
  title: 'Patterns/CommentThread',
  component: CommentThread,
  args: {
    author: { name: 'Dana Editor', email: 'dana@example.com' },
    when: '2 min ago',
    meta: 'on v3',
    quote: 'Revenue grew 12% quarter over quarter, led by EMEA.',
    body: 'Can we add the APAC numbers here? The board will ask.',
    menu: [{ label: 'Dismiss', onSelect: () => {} }],
  },
} satisfies Meta<typeof CommentThread>

export default meta
type Story = StoryObj<typeof meta>

export const Passage: Story = {}

export const ScrollTarget: Story = {
  args: { id: 'comment-thread-42' },
}

export const WholeDocument: Story = {
  args: {
    quote: undefined,
    meta: 'on v3 · whole page',
    body: 'Looks good. Ready for Friday once APAC is in.',
  },
}

export const ActiveWithReplies: Story = {
  args: {
    active: true,
    onShowQuote: () => {},
    replies: [
      {
        id: 'r1',
        author: { name: 'Ada Owner' },
        when: 'just now',
        body: 'Adding them in the next version.',
      },
    ],
    actions: (
      <>
        <Button variant="invisible" size="small">
          Reply
        </Button>
        <Button variant="invisible" size="small">
          Resolve
        </Button>
      </>
    ),
  },
}

export const Resolved: Story = {
  args: { muted: true, status: 'Resolved in v4' },
}
