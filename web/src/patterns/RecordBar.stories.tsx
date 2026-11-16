import { Button } from '@keboola/design'
import {
  MessageSquare as MessageSquareIcon,
  Presentation as PresentationIcon,
} from '@keboola/design/icons'
import type { Meta, StoryObj } from '@storybook/react-vite'
import { useState } from 'react'
import { AgnesSparkle } from './AgnesSparkle'
import { AskAgnesButton } from './AskAgnesButton'
import { IconButton } from './IconButton'
import { KindTile } from './KindTile'
import { RecordBar } from './RecordBar'
import { StatusMark } from './StatusMark'

const meta = {
  title: 'Patterns/RecordBar',
  component: RecordBar,
  parameters: {
    docs: {
      description: {
        component:
          "The slim header over one record shown on the whole screen (an artifact in the viewer, later an inbox item or an agent conversation). Compact by rule: 48px tall, icon buttons `icon-sm` with 16px icons, actions `small`. Left to right: Back, the record's mark, its title, `marks` (status, version picker), then at most one quiet `secondaryAction`, icon `tools` (Present), the one `primaryAction`, a quiet ⋯ `menu`, and one `panel` toggle that shows or hides the side panel; the panel's own tabs choose what it shows. Never a row of per-tab icons. On a phone the wide-only slots hide and the marks move to a second line.",
      },
    },
  },
  args: {
    back: { href: '/artifacts', label: 'Back to Artifacts' },
    title: 'Q3 revenue review (board)',
  },
} satisfies Meta<typeof RecordBar>

export default meta
type Story = StoryObj<typeof meta>

function Full() {
  const [open, setOpen] = useState(true)
  return (
    <RecordBar
      back={{ href: '/artifacts', label: 'Back to Artifacts' }}
      lead={<KindTile kind="page" size={20} />}
      title="Q3 revenue review (board)"
      marks={<StatusMark tone="draft" />}
      assistant={<AskAgnesButton look="pill" href="/chat" label="Ask Agnes" />}
      tools={
        <IconButton label="Present" variant="invisible" size="icon-sm">
          <PresentationIcon aria-hidden size={16} />
        </IconButton>
      }
      primaryAction={<Button size="small">Share</Button>}
      menu={[{ label: 'Copy link', onSelect: () => undefined }]}
      panel={{ open, onToggle: () => setOpen((v) => !v), label: 'Panel', flag: true }}
    />
  )
}

export const Viewer: Story = { render: () => <Full /> }

function CommentsAndAgnesBar() {
  const [view, setView] = useState<'comments' | 'agnes' | null>('agnes')
  const toggle = (next: 'comments' | 'agnes') =>
    setView((current) => (current === next ? null : next))
  return (
    <RecordBar
      back={{ href: '/artifacts', label: 'Back to the artifact' }}
      lead={<KindTile kind="page" size={20} />}
      title="Travel rules"
      primaryAction={<Button size="small">Publish</Button>}
      panel={[
        {
          open: view === 'comments',
          onToggle: () => toggle('comments'),
          text: 'Comments',
          icon: <MessageSquareIcon aria-hidden size={16} />,
          count: 2,
          iconOnly: true,
        },
        {
          open: view === 'agnes',
          onToggle: () => toggle('agnes'),
          text: 'Agnes',
          icon: <AgnesSparkle />,
          iconOnly: true,
          ai: true,
        },
      ]}
    />
  )
}

export const CommentsAndAgnes: Story = { render: () => <CommentsAndAgnesBar /> }

export const Minimal: Story = {}
