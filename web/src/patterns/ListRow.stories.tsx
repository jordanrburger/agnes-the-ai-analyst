import { Button } from '@keboola/design'
import { ChevronDownIcon } from '@keboola/design/icons'
import type { Meta, StoryObj } from '@storybook/react-vite'
import { useRef, useState, type KeyboardEvent, type ReactNode } from 'react'
import { AgentAvatar } from './AgentAvatar'
import { KindTile } from './KindTile'
import { ListRow } from './ListRow'
import { OverflowMenu } from './OverflowMenu'
import { StatusMark } from './StatusMark'

const meta = {
  title: 'Patterns/ListRow',
  component: ListRow,
  parameters: { layout: 'padded' },
  args: { title: 'Weekly pipeline digest' },
} satisfies Meta<typeof ListRow>

export default meta
type Story = StoryObj<typeof meta>

function Column({ children }: { children: ReactNode }) {
  return <div style={{ maxWidth: 360, padding: '0 8px' }}>{children}</div>
}

export const Runs: Story = {
  render: () => (
    <Column>
      <ListRow
        mark={<StatusMark tone="failed" compact />}
        title="Could not reach the CRM connection"
        meta="2:14 PM"
      />
      <ListRow
        mark={<StatusMark tone="found" compact />}
        title="Three renewals slipped to next quarter"
        meta="Yesterday"
      />
      <ListRow
        mark={<StatusMark tone="running" compact />}
        title="Reconciling the March ledger"
        meta="Now"
      />
    </Column>
  ),
}

export const Muted: Story = {
  render: () => (
    <Column>
      <ListRow
        muted
        mark={<StatusMark tone="nothing-new" compact />}
        title="Nothing new"
        meta="9:02 AM"
      />
      <ListRow muted title="Stopped" meta="Mon" />
    </Column>
  ),
}

export const TwoLineTitle: Story = {
  render: () => (
    <Column>
      <ListRow
        mark={<StatusMark tone="found" compact />}
        title="A headline long enough that it wraps onto a second line and is then cut off after the second line of text"
        note="Weekly digest"
        meta="Sep 1"
      />
    </Column>
  ),
}

export const Byline: Story = {
  render: () => (
    <div style={{ maxWidth: 560, padding: '0 8px' }}>
      <ListRow
        byline="Access request · 3 days ago"
        mark={<KindTile kind="page" size={28} />}
        title="Lea Moreau wants to open Hiring plan 2027"
        note="You own this artifact"
        action={
          <Button variant="secondary" size="small">
            Approve
          </Button>
        }
      />
    </div>
  ),
}

export const Selected: Story = {
  render: () => (
    <Column>
      <ListRow title="Weekly pipeline digest" meta="2:14 PM" />
      <ListRow selected title="Close-day ledger check" meta="1:02 PM" />
      <ListRow title="Churn watch" meta="Mon" />
    </Column>
  ),
}

export const Large: Story = {
  parameters: {
    docs: {
      description: {
        story:
          'A list of resources or messages (the Inbox, Your day on Home) uses `size="large"`: the 32px kind tile or a 40px avatar, a 14px semibold title and a 14px second line, centred like the Library and Agents rows. `muted` lets a read item go quiet.',
      },
    },
  },
  render: () => (
    <div style={{ maxWidth: 440, padding: '0 12px' }}>
      <ListRow
        size="large"
        mark={<KindTile kind="doc" tone="library" />}
        title="Data warehouse cost breakdown"
        sub="Wants access · Nora Lind"
        meta="6 days ago"
      />
      <ListRow
        size="large"
        selected
        mark={<KindTile kind="plugins" />}
        title="Campaign ROI readout"
        sub="Review couldn’t run · Olga Petrova"
        meta="5 days ago"
        trailing={<StatusMark tone="needs-you" compact />}
      />
      <ListRow
        size="large"
        muted
        mark={<KindTile kind="agent" dimmed />}
        title="EMEA revenue reconciliation"
        sub="Approved"
        meta="Oct 13"
      />
      <ListRow
        size="large"
        mark={<KindTile kind="table" />}
        title="Connect Linear"
        sub="See your open tasks here."
        action={
          <Button variant="secondary" size="small">
            Connect
          </Button>
        }
      />
    </div>
  ),
}

export const Hero: Story = {
  parameters: {
    docs: {
      description: {
        story:
          'One record that stands above the list it heads, such as the default agent on top of the Agents list, uses `size="hero"`: the mark, title and second line centred in a column, a 15px bold title and a muted 12px line. Hover, selected and focus are the row\'s own. Use it once per list, above the ordinary rows.',
      },
    },
  },
  render: () => (
    <div style={{ maxWidth: 264, padding: '0 12px' }}>
      <ListRow
        size="hero"
        href="#agnes"
        mark={<AgentAvatar seed="agnes" kind="default" size={76} />}
        title="Agnes"
        sub="Your default agent"
      />
      <ListRow
        href="#pipeline"
        mark={<AgentAvatar seed="pipeline" size={28} />}
        title="Pipeline Pal"
      />
      <ListRow
        href="#invoices"
        mark={<AgentAvatar seed="invoices" size={28} />}
        title="Invoice Helper"
      />
    </div>
  ),
}

export const Static: Story = {
  parameters: {
    docs: {
      description: {
        story:
          'A row that opens nothing is `interactive={false}`: same layout, no button, no hover.',
      },
    },
  },
  render: () => (
    <Column>
      <ListRow strong interactive={false} title="Weekly pipeline digest" sub="Mondays at 8:00" />
    </Column>
  ),
}

export const Card: Story = {
  parameters: {
    docs: {
      description: {
        story:
          'A row drawn as a bordered card (a tree of cards, Reporting lines) is `card`: the design-system Card holds the row, the row does not bleed past it, and hover, pressed and focus stay inside the border.',
      },
    },
  },
  render: () => (
    <Column>
      <ListRow
        card
        size="large"
        href="#"
        title="Petra Svobodová"
        sub="VP Product · 3 direct reports"
      />
    </Column>
  ),
}

export const Fold: Story = {
  render: () => (
    <Column>
      <ListRow
        tone="danger"
        expanded
        mark={<StatusMark tone="failed" compact />}
        title="Failed 4 times in a row"
        sub="The CRM connection needs to be signed in again"
        note="Weekly digest"
        meta="2:14 PM"
        trailing={<ChevronDownIcon aria-hidden size={14} />}
      />
      <ListRow mark={<StatusMark tone="failed" compact />} title="Failed" meta="1:14 PM" />
    </Column>
  ),
}

export const WithAction: Story = {
  parameters: {
    docs: {
      description: {
        story:
          'The row opens something; the action beside it does something else. The action is a sibling of the row button, never inside it.',
      },
    },
  },
  render: () => (
    <Column>
      <ListRow
        strong
        title="Weekly pipeline digest"
        sub="Mondays at 8:00 · Next in 2 days"
        noteTone="danger"
        noteMark={<StatusMark tone="failed" bare />}
        note="Failed 2h ago · CRM connection expired"
        action={
          <Button type="button" variant="secondary" size="small">
            Run now
          </Button>
        }
        onClick={() => undefined}
      />
      <ListRow
        strong
        selected
        title="Close-day ledger check"
        sub="Daily at 6:30 · Next tomorrow"
        action={
          <Button type="button" variant="secondary" size="small">
            Run now
          </Button>
        }
      />
    </Column>
  ),
}

export const ActionOnHover: Story = {
  parameters: {
    docs: {
      description: {
        story:
          'A dense list whose rows each carry a menu: `actionReveal="hover"` keeps the ⋯ out of sight until the row is hovered or focused, and always shows it on touch screens.',
      },
    },
  },
  render: () => (
    <Column>
      {['Q3 cost spikes', 'Vendor invoices'].map((title, i) => (
        <ListRow
          key={title}
          href="#"
          clamp={1}
          selected={i === 0}
          title={title}
          actionReveal="hover"
          action={
            <OverflowMenu
              label={`More actions for ${title}`}
              variant="invisible"
              items={[{ label: 'Rename…' }, { label: 'Mark done' }]}
            />
          }
        />
      ))}
    </Column>
  ),
}

const RUNS = ['Reconciling the March ledger', 'Three renewals slipped', 'Nothing new', 'Stopped']

function Listbox() {
  const [selected, setSelected] = useState(RUNS[0])
  const list = useRef<HTMLDivElement>(null)
  const move = (event: KeyboardEvent) => {
    if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return
    const rows = Array.from(list.current?.querySelectorAll<HTMLElement>('[role="option"]') ?? [])
    const next =
      rows[
        rows.indexOf(document.activeElement as HTMLElement) + (event.key === 'ArrowDown' ? 1 : -1)
      ]
    if (!next) return
    event.preventDefault()
    next.focus()
  }
  return (
    <Column>
      <div ref={list} role="listbox" aria-label="Runs" onKeyDown={move}>
        {RUNS.map((run) => (
          <ListRow
            key={run}
            role="option"
            title={run}
            meta="2:14 PM"
            selected={run === selected}
            tabIndex={run === selected ? 0 : -1}
            onClick={() => setSelected(run)}
          />
        ))}
      </div>
    </Column>
  )
}

export const ListboxWithRovingFocus: Story = {
  parameters: {
    docs: {
      description: {
        story:
          'A listbox: the selected row is the one Tab stop, ↑ and ↓ move focus between rows, Enter or click selects.',
      },
    },
  },
  render: () => <Listbox />,
}

const RULE_LINES: [string, string][] = [
  [
    'A clickable row is ListRow',
    'A run, an event, a schedule or a search result that opens something is a ListRow.',
  ],
  [
    'Never a Button with row content',
    'A design system Button is one line and 36px tall at most: a second line spills out of its hover and selected states.',
  ],
  [
    'Never a native button',
    'Features do not render native elements; the pattern owns the one button inside the row.',
  ],
  [
    'Actions sit beside the row',
    'A Run now button is the row\u2019s `action`, a sibling of the row button. Never put a button inside the row.',
  ],
  [
    'States cover the whole row',
    'Hover, pressed, selected and focus use the shared tokens and fill the row edge to edge; the text still lines up with the column.',
  ],
]

export const Rules: Story = {
  parameters: { sheet: true },
  render: () => (
    <ol style={{ maxWidth: 640 }}>
      {RULE_LINES.map(([name, text]) => (
        <li key={name}>
          <b>{name}.</b> {text}
        </li>
      ))}
    </ol>
  ),
}

export const Unread: Story = {
  parameters: {
    docs: {
      description: {
        story:
          '`unread` puts the unread dot after the trailing mark, makes the title bold and the second line full ink, and adds "Unread" to the row\'s accessible name. It is a separate state from a status mark: a row can be unread, need you, both or neither. `onContextMenu` lets a right-click open the row\'s `action` menu.',
      },
    },
  },
  render: () => (
    <Column>
      <ListRow
        href="#sales"
        unread
        mark={<AgentAvatar seed="sales" size={28} />}
        title="Sales Watch"
        sub="A weekly sales check should compare this week with last week"
        clamp={1}
      />
      <ListRow
        href="#pipeline"
        mark={<AgentAvatar seed="pipeline" size={28} />}
        title="Pipeline Monitor"
        sub="The pipeline check ran."
        trailing={<StatusMark tone="failed" label="Failed" compact />}
        clamp={1}
      />
      <ListRow
        href="#travel"
        unread
        mark={<AgentAvatar seed="travel" size={28} />}
        title="Travel Agent"
        sub="You: Suggest three weekend trips from Prague"
        trailing={<StatusMark tone="needs-you" label="Needs you" compact />}
        clamp={1}
      />
    </Column>
  ),
}
