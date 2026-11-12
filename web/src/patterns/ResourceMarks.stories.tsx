import type { Meta, StoryObj } from '@storybook/react-vite'
import { Lock, MessageSquare } from '@keboola/design/icons'
import { AuthorTrust, IconFlag, TagChip, TrustBadge } from './ResourceMarks'

const meta = {
  title: 'Patterns/ResourceMarks',
  component: TagChip,
  args: { children: 'finance' },
} satisfies Meta<typeof TagChip>

export default meta
type Story = StoryObj<typeof meta>

export const Tag: Story = {}

export const Vocabulary: Story = {
  render: () => (
    <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 16 }}>
      <TagChip>finance</TagChip>
      <TagChip active>q4</TagChip>
      <TagChip onSelect={() => {}} selectLabel="Filter by tag finance">
        finance
      </TagChip>
      <TagChip icon={<Lock aria-hidden />} title="board-pack: my label, only you see it">
        board-pack
      </TagChip>
      <IconFlag tooltip="2 open comments">
        <MessageSquare aria-hidden size={14} />2
      </IconFlag>
      <TrustBadge level="verified" />
      <TrustBadge level="community" />
    </div>
  ),
}

export const ShortRow: Story = {
  render: () => (
    <div style={{ display: 'flex', alignItems: 'center', gap: 6, width: 220 }}>
      <TagChip active>finance</TagChip>
      <TagChip>quarterly-revenue-review</TagChip>
      <TagChip icon={<Lock aria-hidden />} title="finance-operations: my label">
        finance-operations
      </TagChip>
    </div>
  ),
}

export const AuthorTrustMarks: Story = {
  render: () => (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 8, fontSize: 14 }}>
      <span style={{ display: 'inline-flex', gap: 6 }}>
        Olga Petrova <AuthorTrust level="community" />
      </span>
      <span style={{ display: 'inline-flex', gap: 6 }}>
        Tomas Berg <AuthorTrust level="verified" />
      </span>
      <span style={{ display: 'inline-flex', gap: 6 }}>
        Acme Data <AuthorTrust level="org" />
      </span>
    </div>
  ),
}
