import { Pin, Users } from '@keboola/design/icons'
import type { Meta, StoryObj } from '@storybook/react-vite'
import { useState } from 'react'
import { AgentAvatar } from './AgentAvatar'
import { ConversationFlag, ConversationList, type ConversationGroup } from './ConversationList'

interface Chat {
  id: string
  title: string
  preview: string
  time: string
  pinned?: boolean
  shared?: boolean
}

const GROUPS: ConversationGroup<Chat>[] = [
  {
    key: 'today',
    label: 'Today',
    rows: [
      {
        id: 'a',
        title: 'Why did churn spike in September?',
        preview:
          'Most of the spike comes from three accounts on the legacy plan that renewed late.',
        time: '6:51 PM',
        pinned: true,
      },
      {
        id: 'b',
        title: 'Weekly revenue summary',
        preview: 'Revenue grew 12% week over week, led by the EMEA self-serve segment.',
        time: '9:14 AM',
        shared: true,
      },
    ],
  },
  {
    key: 'yesterday',
    label: 'Yesterday',
    rows: [
      {
        id: 'c',
        title: 'Which tables have no owner?',
        preview: 'Seven tables in the finance bucket have no owner set.',
        time: 'Oct 21',
      },
    ],
  },
  {
    key: 'september',
    label: 'September',
    rows: [
      {
        id: 'd',
        title: 'Draft the board update',
        preview: 'Here is a first draft with the four headline numbers.',
        time: 'Sep 12',
      },
    ],
  },
]

function Demo() {
  const [selected, setSelected] = useState<ReadonlySet<string>>(new Set())
  return (
    <div style={{ maxWidth: 720 }}>
      <ConversationList
        label="Conversations"
        groups={GROUPS}
        rowKey={(row) => row.id}
        content={(row) => ({
          title: row.title,
          href: '#',
          avatar: <AgentAvatar seed="" kind="default" size={32} />,
          preview: row.preview,
          time: row.time,
          flags:
            row.pinned || row.shared ? (
              <>
                {row.pinned && <ConversationFlag icon={<Pin size={14} />} label="Pinned" />}
                {row.shared && <ConversationFlag icon={<Users size={14} />} label="Shared" />}
              </>
            ) : undefined,
        })}
        selection={{
          selected,
          onChange: setSelected,
          label: (row) => `Select ${row.title}`,
        }}
        menu={() => [
          { label: 'Pin', onSelect: () => undefined },
          { label: 'Archive', onSelect: () => undefined },
        ]}
        menuLabel={(row) => `Actions for ${row.title}`}
      />
    </div>
  )
}

const meta = {
  title: 'Patterns/ConversationList',
  component: Demo,
  parameters: { layout: 'padded' },
} satisfies Meta<typeof Demo>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = {}
