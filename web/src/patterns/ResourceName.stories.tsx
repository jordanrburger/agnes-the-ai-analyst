import type { Meta, StoryObj } from '@storybook/react-vite'
import { Badge, Button } from '@keboola/design'
import { MoreHorizontal } from '@keboola/design/icons'
import { useState } from 'react'
import { ResourceName } from './ResourceName'

const meta = {
  title: 'Patterns/ResourceName',
  component: ResourceName,
  args: {
    kind: 'data',
    title: 'Sales pipeline',
    href: '#',
    meta: 'Open opportunities and closed-won deals from the CRM',
  },
} satisfies Meta<typeof ResourceName>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = {}

function Folder() {
  const [open, setOpen] = useState(true)
  return (
    <div style={{ display: 'grid', gap: 12, maxWidth: 520 }}>
      <ResourceName
        kind="folder"
        title="Q3 board pack"
        href="#"
        meta="6 files"
        expand={{ open, onToggle: () => setOpen(!open), label: 'Show files in Q3 board pack' }}
      />
      {open && (
        <>
          <ResourceName kind="doc" title="KPI summary Q3.csv" href="#" meta="CSV" nested />
          <ResourceName kind="doc" title="CFO commentary.md" href="#" meta="MD" nested />
        </>
      )}
      <ResourceName kind="doc" title="Org chart" href="#" meta="PNG" alignWithExpand />
    </div>
  )
}

export const FolderWithFiles: Story = { render: () => <Folder /> }

export const WithBadge: Story = {
  args: {
    kind: 'skill',
    title: 'pricing-quote-checker',
    meta: 'Checks a draft quote against the discount approval matrix',
    badge: <Badge color="gray-inverse">Community</Badge>,
  },
}

export const CardWithActions: Story = {
  args: {
    variant: 'card',
    kind: 'skill',
    title: 'pricing-quote-checker',
    meta: 'Checks a draft quote against the discount approval matrix',
    detail: 'Skill · Private',
    actions: (
      <Button variant="invisible" size="icon-xs" aria-label="More actions">
        <MoreHorizontal aria-hidden size={16} />
      </Button>
    ),
  },
  render: (args) => (
    <div style={{ maxWidth: 360 }}>
      <ResourceName {...args} />
    </div>
  ),
}

export const Card: Story = {
  args: {
    variant: 'card',
    kind: 'plugins',
    title: 'agnes-analyst',
    meta: 'Analyst rails for working with Agnes data: discovering tables, choosing the right query path, and looking up metric definitions before computing them.',
    detail: 'Plugin · Your organization',
  },
  render: (args) => (
    <div style={{ maxWidth: 360 }}>
      <ResourceName {...args} />
    </div>
  ),
}

export const CardGridAligned: Story = {
  render: () => (
    <div className="index-cards" style={{ maxWidth: 760 }}>
      {[
        {
          title: 'Quote checker',
          meta: 'Checks a draft quote against the discount matrix and flags who signs off',
        },
        { title: 'Board pack writer' },
      ].map((item) => (
        <div key={item.title} className="index-card">
          <div className="index-card__body">
            <ResourceName
              variant="card"
              kind="skill"
              title={item.title}
              meta={item.meta}
              titleLines={1}
              pinDetail
              detail="Olga Petrova · Added Oct 9, 2026"
            />
          </div>
        </div>
      ))}
    </div>
  ),
}

export const WithoutTile: Story = {
  args: {
    kind: undefined,
    title: 'Partner program scorecard',
    lead: <Badge variant="tag">sales</Badge>,
    meta: 'Partner-sourced revenue and deal velocity by partner tier.',
    flags: <Badge color="blue-inverse">New</Badge>,
  },
  render: (args) => (
    <div style={{ maxWidth: 520 }}>
      <ResourceName {...args} />
    </div>
  ),
}

export const RowWithWrappedLines: Story = {
  parameters: {
    docs: {
      description: {
        story:
          'In a table row the title and the second line are one line each by default. `titleLines` and `metaLines` let them wrap up to that many lines before they are cut, for a long name or a list of values on a phone.',
      },
    },
  },
  args: {
    kind: undefined,
    href: undefined,
    title: 'A connector with a very long name that keeps going to show how the list wraps',
    meta: 'one.example.com, two.example.com, three.example.com and 1 more domain, all listed in Edit',
    titleLines: 3,
    metaLines: 4,
  },
  render: (args) => (
    <div style={{ maxWidth: 240 }}>
      <ResourceName {...args} />
    </div>
  ),
}
