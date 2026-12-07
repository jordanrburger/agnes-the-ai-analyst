import type { Meta, StoryObj } from '@storybook/react-vite'
import { useState } from 'react'
import { ListSearch, LongList, QuickFilterBar, QuickFiltered } from './LongList'
import { useQuickFilter } from './quickFilter'

const ROWS = Array.from({ length: 120 }, (_, i) => `orders_${String(i).padStart(3, '0')}`)

function Demo({ count }: { count: number }) {
  return (
    <LongList
      rows={ROWS.slice(0, count)}
      noun={{ one: 'table', other: 'tables' }}
      matches={(row, term) => row.includes(term)}
      initialCount={10}
    >
      {(visible, state) =>
        state === 'nothing_found' ? (
          <p>No tables match.</p>
        ) : (
          <ul>
            {visible.map((row) => (
              <li key={row}>{row}</li>
            ))}
          </ul>
        )
      }
    </LongList>
  )
}

const meta = {
  title: 'Patterns/LongList',
  component: Demo,
  args: { count: 120 },
} satisfies Meta<typeof Demo>

export default meta
type Story = StoryObj<typeof meta>

export const Long: Story = {}

export const Short: Story = { args: { count: 6 } }

function HeaderSearchDemo() {
  const [term, setTerm] = useState('')
  const noun = { one: 'table', other: 'tables' }
  return (
    <div>
      <ListSearch count={ROWS.length} noun={noun} value={term} onChange={setTerm} />
      <LongList
        rows={ROWS}
        term={term}
        noun={noun}
        matches={(row, t) => row.includes(t)}
        initialCount={10}
      >
        {(visible) => (
          <ul>
            {visible.map((row) => (
              <li key={row}>{row}</li>
            ))}
          </ul>
        )}
      </LongList>
    </div>
  )
}

export const SearchOwnedByThePage: Story = {
  render: () => <HeaderSearchDemo />,
}

function RevealDemo() {
  const [expanded, setExpanded] = useState(false)
  return (
    <div>
      <button type="button" onClick={() => setExpanded(true)}>
        Go to orders_100
      </button>
      <LongList
        rows={ROWS}
        noun={{ one: 'table', other: 'tables' }}
        matches={(row, t) => row.includes(t)}
        initialCount={10}
        expanded={expanded}
        onExpandedChange={setExpanded}
      >
        {(visible) => (
          <ul>
            {visible.map((row) => (
              <li key={row}>{row}</li>
            ))}
          </ul>
        )}
      </LongList>
    </div>
  )
}

export const ExpandedByThePage: Story = {
  render: () => <RevealDemo />,
}

const QUICK_ROWS = ['orders', 'customers', 'invoices', 'refunds', 'shipments', 'returns', 'čísla']

function QuickFilteredDemo() {
  const filter = useQuickFilter(QUICK_ROWS, {
    text: (row) => row,
    noun: { one: 'table', other: 'tables' },
  })
  return (
    <QuickFiltered filter={filter}>
      <ul>
        {filter.found.map((row) => (
          <li key={row}>{row}</li>
        ))}
      </ul>
    </QuickFiltered>
  )
}

export const QuickFilteredList: Story = {
  name: 'QuickFiltered: the field ActivityList, CollapsibleList and LandingList draw above 6 items',
  render: () => <QuickFilteredDemo />,
}

export const QuickFilterBarAlone: Story = {
  render: () => (
    <QuickFilterBar
      total={12}
      noun={{ one: 'run', other: 'runs' }}
      value="fail"
      onChange={() => {}}
      count="3 of 12"
    />
  ),
}
