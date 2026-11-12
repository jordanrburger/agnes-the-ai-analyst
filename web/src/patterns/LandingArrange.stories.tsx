import type { Meta, StoryObj } from '@storybook/react-vite'
import { useState } from 'react'
import { LayoutTemplate, Plus } from '@keboola/design/icons'
import {
  LandingArrange,
  LandingArrangeBar,
  LandingArrangeMenu,
  type LandingWidth,
} from './LandingArrange'
import { LandingCard } from './LandingPage'
import { ListRow } from './ListRow'

const rows = (n: number, what: string) =>
  Array.from({ length: n }, (_, i) => (
    <ListRow key={i} size="large" href="#" title={`${what} ${i + 1}`} sub="A muted line" />
  ))

const SECTIONS: { key: string; label: string; rows: number }[] = [
  { key: 'needs', label: 'Needs you', rows: 9 },
  { key: 'today', label: 'Today', rows: 3 },
  { key: 'tasks', label: 'Tasks', rows: 6 },
  { key: 'new', label: 'New for you', rows: 2 },
]

function Arranged({ editing }: { editing: boolean }) {
  const [order, setOrder] = useState(SECTIONS.map((s) => s.key))
  const [widths, setWidths] = useState<Record<string, LandingWidth>>({})
  const [hidden, setHidden] = useState<string[]>([])
  const items = order
    .filter((key) => !hidden.includes(key))
    .map((key) => {
      const section = SECTIONS.find((s) => s.key === key)!
      return {
        key,
        label: section.label,
        width: widths[key] ?? 'half',
        note:
          key === 'needs' && !editing ? (
            <>
              <span className="landing-arrange__flag-label">Moved up today</span>
              <span>
                Needs you is above your usual order because your agent Daily revenue report failed.
              </span>
            </>
          ) : undefined,
        node: (
          <LandingCard title={section.label} count={section.rows}>
            {rows(section.rows, section.label)}
          </LandingCard>
        ),
      }
    })
  return (
    <div style={{ maxWidth: 1100 }}>
      <LandingArrange
        label="Sections"
        items={items}
        editing={editing}
        onReorder={setOrder}
        onWidth={(key, width) => setWidths({ ...widths, [key]: width })}
        hidden={SECTIONS.filter((s) => hidden.includes(s.key))}
        onHide={(key) => setHidden([...hidden, key])}
      />
      {editing && (
        <LandingArrangeBar title="Arranging Home" hint="Drag a section by its handle">
          <LandingArrangeMenu
            label="Layouts"
            heading="Start from a layout"
            icon={<LayoutTemplate size={14} aria-hidden />}
            options={[
              { key: 'day', label: 'My day', description: 'Today first', current: true },
              { key: 'inbox', label: 'Inbox zero', description: 'What needs you first' },
            ]}
            onSelect={() => setOrder(SECTIONS.map((s) => s.key))}
          />
          <LandingArrangeMenu
            add
            keepFocus
            label="Add section"
            heading="Hidden sections"
            empty="All sections are on Home"
            icon={<Plus size={14} aria-hidden />}
            count={hidden.length}
            countLabel={`${hidden.length} hidden`}
            options={SECTIONS.filter((s) => hidden.includes(s.key)).map((s) => ({
              key: s.key,
              label: s.label,
              description: `${s.rows} rows`,
            }))}
            onSelect={(key) => setHidden(hidden.filter((k) => k !== key))}
          />
        </LandingArrangeBar>
      )}
    </div>
  )
}

const meta = {
  title: 'Patterns/LandingArrange',
  component: LandingArrange,
  args: { label: 'Sections', items: [] },
} satisfies Meta<typeof LandingArrange>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = { render: () => <Arranged editing={false} /> }

export const Arranging: Story = { render: () => <Arranged editing /> }
