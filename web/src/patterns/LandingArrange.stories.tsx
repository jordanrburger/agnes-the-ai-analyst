import type { Meta, StoryObj } from '@storybook/react-vite'
import { useState } from 'react'
import { LandingArrange, LandingArrangeBar, type LandingWidth } from './LandingArrange'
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
  const items = order.map((key) => {
    const section = SECTIONS.find((s) => s.key === key)!
    return {
      key,
      label: section.label,
      width: widths[key] ?? 'half',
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
      />
      {editing && (
        <LandingArrangeBar title="Arranging Home" hint="Drag a section by its handle">
          <span />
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
