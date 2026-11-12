import type { Meta, StoryObj } from '@storybook/react-vite'
import { useState } from 'react'
import { expect, userEvent, within } from 'storybook/test'
import { DetailPage } from './DetailPage'
import { ListPaneHeader } from './ListPaneHeader'
import { ListPanePage } from './ListPanePage'
import { ListRow } from './ListRow'
import { StateView } from './StateView'

const GROUPS = [
  { id: 'everyone', name: 'Everyone', sub: '9 members · 55 grants' },
  { id: 'finance', name: 'Finance', sub: '4 members · 10 grants' },
  { id: 'sales', name: 'Sales Ops', sub: '3 members · 6 grants' },
  { id: 'legal', name: 'Legal', sub: '2 members · 1 grant' },
]

function Demo({ start = 'finance' }: { start?: string }) {
  const [open, setOpen] = useState<string | undefined>(start || undefined)
  const selected = GROUPS.find((g) => g.id === open)
  const list = (
    <div className="split-view__list">
      <ListPaneHeader title="Groups" />
      <div className="split-view__rows">
        {GROUPS.map((group) => (
          <ListRow
            key={group.id}
            title={group.name}
            sub={group.sub}
            selected={group.id === open}
            onClick={() => setOpen(group.id)}
          />
        ))}
      </div>
    </div>
  )
  const pane = selected ? (
    <DetailPage<typeof selected>
      key={selected.id}
      query={{ data: selected, isPending: false, isError: false }}
      wide
      loading="Loading group"
      notFound="This group no longer exists."
      header={(group) => ({ eyebrow: 'Group', title: group.name, subtitle: group.sub })}
      sections={() => [
        {
          id: 'members',
          title: 'Members',
          body: <p>The record scrolls on its own; the list and the page header stay put.</p>,
        },
      ]}
    />
  ) : null
  return (
    <ListPanePage
      header={{ title: 'Access', subtitle: 'Groups decide who can use what.' }}
      list={list}
      pane={pane}
      paneKey={selected?.id}
      recordOpen={Boolean(open)}
      empty={<StateView state="empty" message="Pick a group to see its members." />}
    />
  )
}

const meta = {
  title: 'Patterns/ListPanePage',
  component: Demo,
  parameters: {
    layout: 'fullscreen',
    docs: {
      description: {
        component:
          'A list beside the open record, under the page header and tabs. The list and the record each scroll on their own and the page never does. On a phone the list comes first and an open record fills the page.',
      },
    },
  },
} satisfies Meta<typeof Demo>

export default meta
type Story = StoryObj<typeof meta>

export const HowItWorks: Story = {
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await userEvent.click(canvas.getByText('Legal'))
    await expect(canvas.getByRole('heading', { name: 'Legal', level: 1 })).toBeInTheDocument()
  },
}

export const NothingOpen: Story = { args: { start: '' } }
