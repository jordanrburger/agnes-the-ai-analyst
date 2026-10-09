import { fireEvent, render, screen } from '@testing-library/react'
import { useState } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { BulkBar } from './BulkBar'
import { IndexBody } from './IndexBody'

interface Row {
  id: string
  title: string
  owned: boolean
}

const ROWS: Row[] = [
  { id: 'a', title: 'One', owned: true },
  { id: 'b', title: 'Two', owned: true },
  { id: 'c', title: 'Three', owned: false },
]

function Harness({ onArchive }: { onArchive: (ids: string[]) => void }) {
  const [selected, setSelected] = useState<ReadonlySet<string>>(new Set())
  return (
    <>
      <IndexBody
        columns={[{ id: 'title', header: 'Title', cell: (r: Row) => r.title }]}
        rows={ROWS}
        rowKey={(r) => r.id}
        state="ready"
        messages={{ loading: 'Loading', empty: 'Empty' }}
        selection={{
          selected,
          onChange: setSelected,
          label: (r) => `Select ${r.title}`,
          selectable: (r) => r.owned,
        }}
      />
      <BulkBar
        count={selected.size}
        label="Actions for selected"
        actions={[{ label: 'Archive', onClick: () => onArchive([...selected]) }]}
        onClear={() => setSelected(new Set())}
      />
    </>
  )
}

describe('row selection with BulkBar', () => {
  it('selects all selectable rows, acts on them and clears', () => {
    const onArchive = vi.fn()
    render(<Harness onArchive={onArchive} />)
    expect(screen.queryByRole('group', { name: 'Actions for selected' })).toBeNull()
    expect(screen.queryByRole('checkbox', { name: 'Select Three' })).toBeNull()

    fireEvent.click(screen.getByRole('checkbox', { name: 'Select all shown' }))
    expect(screen.getByText('2 selected')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Archive' }))
    expect(onArchive).toHaveBeenCalledWith(['a', 'b'])

    fireEvent.click(screen.getByRole('button', { name: 'Clear' }))
    expect(screen.queryByRole('group', { name: 'Actions for selected' })).toBeNull()
  })

  it('marks the head checkbox mixed when only some rows are chosen', () => {
    render(<Harness onArchive={() => {}} />)
    fireEvent.click(screen.getByRole('checkbox', { name: 'Select One' }))
    expect(screen.getByRole('checkbox', { name: 'Select all shown' })).toHaveAttribute(
      'aria-checked',
      'mixed',
    )
  })
})
