import { Button } from '@keboola/design'
import type { Meta, StoryObj } from '@storybook/react-vite'
import { ActorHeader } from './ActorHeader'
import { KindTile } from './KindTile'

const meta = {
  title: 'Patterns/ActorHeader',
  component: ActorHeader,
  parameters: { layout: 'padded' },
  args: {
    face: <KindTile kind="agent" size={44} />,
    glow: true,
    name: 'Monthly close checker',
    status: { tone: 'failed' },
    meta: ['Yours', 'Shared with Finance, Sales Ops', '5 schedules'],
    primaryAction: <Button>Start chat</Button>,
    menu: [
      { label: 'Edit', href: '#edit' },
      { label: 'Share…', onSelect: () => {} },
      { label: 'Delete', onSelect: () => {}, danger: true },
    ],
  },
} satisfies Meta<typeof ActorHeader>

export default meta
type Story = StoryObj<typeof meta>

export const Owned: Story = {
  parameters: {
    docs: {
      description: {
        story:
          'An agent you own: one meta line with the status (only when it is not healthy), whose it is, who can use it and how many schedules; Start chat, then Edit, Share and Delete behind ⋯. The glow stays inside the header.',
      },
    },
  },
}

export const SharedWithYou: Story = {
  parameters: {
    docs: {
      description: {
        story: 'Shared with you and healthy: no status, the owner and how it reached you; no menu.',
      },
    },
  },
  args: {
    face: <KindTile kind="agent" size={44} />,
    name: 'Partner deal-desk',
    status: undefined,
    meta: ['Maximilian van den Berg-Oppenheimer’s', 'Shared with you via Finance'],
    menu: undefined,
  },
}

export const Draft: Story = {
  parameters: {
    docs: {
      description: {
        story: 'A draft: no glow, Edit as the one visible button, the rest behind ⋯.',
      },
    },
  },
  args: {
    face: <KindTile kind="agent" size={44} />,
    glow: false,
    name: 'Invoice lookup',
    status: undefined,
    meta: ['Yours', 'Not published yet'],
    primaryAction: undefined,
    secondaryAction: <Button variant="secondary">Edit</Button>,
    menu: [{ label: 'Delete', onSelect: () => {}, danger: true }],
  },
}

export const LongName: Story = {
  parameters: {
    docs: {
      description: { story: 'A long name stops at two lines; the actions keep their place.' },
    },
  },
  args: {
    face: <KindTile kind="agent" size={44} />,
    name: 'Quarterly EMEA commercial excellence revenue reconciliation and forecasting assistant',
    status: undefined,
  },
}
