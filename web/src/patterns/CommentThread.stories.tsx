import { Button } from '@keboola/design'
import { HeartIcon, ThumbsDownIcon, ThumbsUpIcon } from '@keboola/design/icons'
import type { Meta, StoryObj } from '@storybook/react-vite'
import { CommentReactionsBar, CommentThread, type CommentReaction } from './CommentThread'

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

const reactions = (mine: string | null, up: string[], heart: string[]): CommentReaction[] => [
  {
    key: 'up',
    label: 'Thumbs up',
    icon: <ThumbsUpIcon size={14} />,
    tone: 'warn',
    count: up.length,
    names: up,
    mine: mine === 'up',
  },
  {
    key: 'down',
    label: 'Thumbs down',
    icon: <ThumbsDownIcon size={14} />,
    tone: 'warn',
    count: 0,
    names: [],
    mine: false,
  },
  {
    key: 'heart',
    label: 'Heart',
    icon: <HeartIcon size={14} />,
    tone: 'danger',
    count: heart.length,
    names: heart,
    mine: mine === 'heart',
  },
]

export const WithReactions: Story = {
  args: {
    reactions: {
      items: reactions('up', ['You', 'Ada Owner'], ['Petr Reader']),
      onToggle: () => {},
    },
    replies: [
      {
        id: 'r1',
        author: { name: 'Ada Owner' },
        when: 'just now',
        body: 'Adding them in the next version.',
        reactions: {
          items: reactions(null, ['Dana Editor'], []),
          readOnlyReason: 'You can’t react to your own comment',
        },
      },
    ],
  },
}

export const ReactionTakeBackOnly: Story = {
  render: () => (
    <CommentReactionsBar
      reactions={{
        items: reactions('up', ['You', 'Ada Owner'], ['Dana Editor']).map((item) => ({
          ...item,
          locked: !item.mine,
        })),
        onToggle: () => {},
        readOnlyReason: 'Commenting is closed here; you can still take back your own Reaction',
      }}
    />
  ),
}

export const ReactionsBarOnItsOwn: Story = {
  render: () => (
    <CommentReactionsBar
      reactions={{ items: reactions('heart', ['Ada Owner'], ['You']), onToggle: () => {} }}
    />
  ),
}

export const NoReactionsYet: Story = {
  render: () => (
    <CommentReactionsBar reactions={{ items: reactions(null, [], []), onToggle: () => {} }} />
  ),
}
