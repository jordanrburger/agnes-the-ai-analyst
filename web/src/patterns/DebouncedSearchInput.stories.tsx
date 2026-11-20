import type { Meta, StoryObj } from '@storybook/react-vite'
import { useId, useState, type KeyboardEvent } from 'react'
import { DebouncedSearchInput } from './DebouncedSearchInput'
import { ListRow } from './ListRow'
import { matchesAllTerms } from './quickFilter'

const meta = {
  title: 'Patterns/DebouncedSearchInput',
  component: DebouncedSearchInput,
  args: { q: undefined, label: 'Search artifacts', placeholder: 'Search titles and text' },
} satisfies Meta<typeof DebouncedSearchInput>

export default meta
type Story = StoryObj<typeof meta>

function Demo(args: Parameters<typeof DebouncedSearchInput>[0]) {
  const [q, setQ] = useState<string | undefined>(undefined)
  return (
    <div role="search" className="fbar__search">
      <DebouncedSearchInput {...args} q={q} onCommit={setQ} />
      <p className="muted">Committed: {q || 'nothing yet'}</p>
    </div>
  )
}

export const Default: Story = {
  args: { onCommit: () => {} },
  render: (args) => <Demo {...args} />,
}

const UNITS = ['Finance', 'Finance / Treasury', 'Engineering', 'Engineering / Platform', 'Sales']

function SuggestionsDemo(args: Parameters<typeof DebouncedSearchInput>[0]) {
  const listId = useId()
  const [q, setQ] = useState<string | undefined>(undefined)
  const [active, setActive] = useState(-1)
  const [picked, setPicked] = useState<string | null>(null)
  const term = q?.trim() ?? ''
  const shown = term ? UNITS.filter((unit) => matchesAllTerms(unit, term)) : []
  const open = shown.length > 0
  const at = Math.min(active, shown.length - 1)
  const onKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (!open) return
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault()
      const step = event.key === 'ArrowDown' ? 1 : -1
      setActive(
        at < 0 ? (step > 0 ? 0 : shown.length - 1) : (at + step + shown.length) % shown.length,
      )
    } else if (event.key === 'Enter' && at >= 0) {
      event.preventDefault()
      setPicked(shown[at] ?? null)
    }
  }
  return (
    <div role="search" className="fbar__search tw:flex-col tw:items-stretch">
      <DebouncedSearchInput
        {...args}
        q={q}
        suggestions={{
          listId,
          open,
          activeId: at >= 0 ? `${listId}-${at}` : undefined,
          onKeyDown,
        }}
        onCommit={(next) => {
          setQ(next)
          setActive(-1)
        }}
      />
      {open && (
        <div id={listId} role="listbox" aria-label="Units">
          {shown.map((unit, index) => (
            <ListRow
              key={unit}
              id={`${listId}-${index}`}
              role="option"
              tabIndex={-1}
              selected={index === at}
              title={unit}
              onMouseDown={(event) => event.preventDefault()}
              onClick={() => setPicked(unit)}
            />
          ))}
        </div>
      )}
      <p className="muted">Picked: {picked ?? 'nothing yet'}</p>
    </div>
  )
}

export const WithSuggestions: Story = {
  args: { label: 'Find a unit', placeholder: 'Find a unit', onCommit: () => {} },
  render: (args) => <SuggestionsDemo {...args} />,
}

export const WithMaxLength: Story = {
  args: { onCommit: () => {}, maxLength: 20, label: 'Search with a 20-character limit' },
  render: (args) => <Demo {...args} />,
}
