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

function Harness({ onArchive, rows = ROWS }: { onArchive: (ids: string[]) => void; rows?: Row[] }) {
  const [selected, setSelected] = useState<ReadonlySet<string>>(new Set())
  return (
    <>
      <IndexBody
        columns={[{ id: 'title', header: 'Title', cell: (r: Row) => r.title }]}
        rows={rows}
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
    expect(screen.queryByRole('button', { name: 'Archive' })).toBeNull()
    expect(screen.queryByRole('checkbox', { name: 'Select Three' })).toBeNull()

    fireEvent.click(screen.getByRole('checkbox', { name: /select all/i }))
    fireEvent.click(screen.getByRole('button', { name: 'Archive' }))
    expect(onArchive).toHaveBeenCalledWith(['a', 'b'])

    fireEvent.click(screen.getByRole('button', { name: /clear/i }))
    expect(screen.queryByRole('button', { name: 'Archive' })).toBeNull()
  })

  it('selects every shown row when only some are chosen', () => {
    const onArchive = vi.fn()
    render(<Harness onArchive={onArchive} />)
    fireEvent.click(screen.getByRole('checkbox', { name: 'Select One' }))
    fireEvent.click(screen.getByRole('checkbox', { name: /select all/i }))
    fireEvent.click(screen.getByRole('button', { name: 'Archive' }))
    expect(onArchive).toHaveBeenCalledWith(['a', 'b'])
  })

  it('drops a chosen row once it is no longer shown', () => {
    const onArchive = vi.fn()
    const { rerender } = render(<Harness onArchive={onArchive} />)
    fireEvent.click(screen.getByRole('checkbox', { name: /select all/i }))
    rerender(<Harness onArchive={onArchive} rows={ROWS.slice(1)} />)
    fireEvent.click(screen.getByRole('button', { name: 'Archive' }))
    expect(onArchive).toHaveBeenCalledWith(['b'])
  })

  it('reserves room under the list only while the bar is shown', () => {
    const { container } = render(<Harness onArchive={vi.fn()} />)
    expect(container.querySelector('.bulk-bar__clearance')).toBeNull()

    fireEvent.click(screen.getByRole('checkbox', { name: 'Select One' }))
    expect(container.querySelector('.bulk-bar__clearance')).not.toBeNull()

    fireEvent.click(screen.getByRole('button', { name: /clear/i }))
    expect(container.querySelector('.bulk-bar__clearance')).toBeNull()
  })

  it('sizes the reserved room to the bar height', () => {
    const heights = vi.spyOn(HTMLElement.prototype, 'offsetHeight', 'get').mockReturnValue(88)
    const { container } = render(<Harness onArchive={vi.fn()} />)
    fireEvent.click(screen.getByRole('checkbox', { name: 'Select One' }))
    expect(container.querySelector<HTMLElement>('.bulk-bar__clearance')?.style.height).toBe('88px')
    heights.mockRestore()
  })
})
