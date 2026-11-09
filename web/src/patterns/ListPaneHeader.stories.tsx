import { Button } from '@keboola/design'
import { ListFilter, PlusIcon, SlidersHorizontal } from '@keboola/design/icons'
import { useState } from 'react'
import type { Meta, StoryObj } from '@storybook/react-vite'
import { ListPaneHeader, type ListPaneTab } from './ListPaneHeader'

const meta = {
  title: 'Patterns/ListPaneHeader',
  component: ListPaneHeader,
  parameters: {
    layout: 'padded',
    docs: {
      description: {
        component:
          'The top of a list that sits beside the record it opens (Inbox, Agents): the list name, its icon actions on the right, its views as a design system `ToggleGroup` and, when the list has one, its search. Title, views, search and rows share one left edge. The views are one Tab stop: arrow keys move between them and Space or Enter picks one, which the page records without a new history step; a click adds one. Clicking the view already shown does nothing. When the views do not fit, the row scrolls sideways with a faded edge.',
      },
    },
  },
  args: { title: 'Agents' },
} satisfies Meta<typeof ListPaneHeader>

export default meta
type Story = StoryObj<typeof meta>

const AGENT_VIEWS: ListPaneTab[] = [
  { value: 'all', label: 'All' },
  { value: 'needs_you', label: 'Needs you', count: 3 },
  { value: 'mine', label: 'Mine' },
  { value: 'shared', label: 'Shared with me' },
  { value: 'scheduled', label: 'Scheduled' },
]

function IconAction({ label, icon }: { label: string; icon: React.ReactNode }) {
  return (
    <Button type="button" variant="invisible" size="icon-sm" aria-label={label}>
      {icon}
    </Button>
  )
}

function AgentsHead({ width, phone = false }: { width: number; phone?: boolean }) {
  const [value, setValue] = useState('all')
  const [term, setTerm] = useState('')
  return (
    <div style={{ width }}>
      <ListPaneHeader
        title="Agents"
        phone={phone}
        fillViews
        actions={
          <>
            <IconAction label="Filter" icon={<ListFilter aria-hidden size={16} />} />
            <IconAction label="Display" icon={<SlidersHorizontal aria-hidden size={16} />} />
            <IconAction label="New agent" icon={<PlusIcon aria-hidden size={16} />} />
          </>
        }
        tabs={{ label: 'Show agents', value, onChange: setValue, items: AGENT_VIEWS }}
        search={{
          label: 'Search agents',
          placeholder: 'Search agents…',
          value: term,
          onChange: setTerm,
        }}
      />
    </div>
  )
}

function InboxHead() {
  const [value, setValue] = useState('needs_you')
  return (
    <div style={{ width: 400 }}>
      <ListPaneHeader
        title="Inbox"
        actions={
          <>
            <IconAction label="Filter" icon={<ListFilter aria-hidden size={16} />} />
            <IconAction label="Display" icon={<SlidersHorizontal aria-hidden size={16} />} />
          </>
        }
        tabs={{
          label: 'Inbox sections',
          value,
          onChange: setValue,
          items: [
            { value: 'needs_you', label: 'Needs you', count: 3 },
            { value: 'updates', label: 'Updates', count: 12, unread: true },
          ],
        }}
      />
    </div>
  )
}

export const AgentsWithSearch: Story = {
  parameters: {
    docs: {
      description: {
        story:
          'The Agents list: `fillViews` stretches the views across the row so they line up with the search under them, and the views share the spare width.',
      },
    },
  },
  render: () => <AgentsHead width={440} />,
}

export const InboxNaturalWidth: Story = {
  parameters: {
    docs: {
      description: {
        story:
          'The Inbox: two views at their natural width, from the left edge, and no search. The dot marks updates not yet read.',
      },
    },
  },
  render: () => <InboxHead />,
}

export const OverflowOnPhone: Story = {
  parameters: {
    docs: {
      description: {
        story:
          'On a phone the icon actions get 44px targets. Views that do not fit keep their natural width and scroll sideways, with the hidden side faded.',
      },
    },
  },
  render: () => <AgentsHead width={340} phone />,
}

export const Dark: Story = {
  globals: { theme: 'dark' },
  parameters: {
    docs: {
      description: {
        story:
          'The same head in the dark theme; the selected view is the design system’s dark pill.',
      },
    },
  },
  render: () => <AgentsHead width={440} />,
}

function CollapsibleSearchHead() {
  const [term, setTerm] = useState('')
  return (
    <div style={{ width: 280 }}>
      <ListPaneHeader
        title="Agents"
        actions={
          <Button type="button" variant="invisible" size="icon-sm" aria-label="New agent">
            <PlusIcon aria-hidden size={16} />
          </Button>
        }
        search={{
          label: 'Search agents',
          placeholder: 'Search agents…',
          value: term,
          onChange: setTerm,
          collapsible: true,
        }}
      />
    </div>
  )
}

export const CollapsibleSearch: Story = {
  parameters: {
    docs: {
      description: {
        story:
          '`search.collapsible`: a magnifier among the icon actions instead of a standing field. A click opens the field and focuses it; Esc clears it, a second Esc or leaving it empty folds it back and returns focus to the magnifier. A field that holds text stays open. The simple Agents list uses it.',
      },
    },
  },
  render: () => <CollapsibleSearchHead />,
}
