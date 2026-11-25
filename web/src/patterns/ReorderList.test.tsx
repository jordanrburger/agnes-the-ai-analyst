import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { ReorderList } from './ReorderList'

const items = [
  { id: 'a', title: 'Alpha' },
  { id: 'b', title: 'Beta' },
  { id: 'c', title: 'Gamma' },
]

describe('ReorderList', () => {
  it('moves a row with Alt and the arrow keys on its handle', () => {
    const onMove = vi.fn()
    render(<ReorderList label="Docs" items={items} onMove={onMove} />)
    const handle = screen.getByRole('button', { name: /Move Beta/ })
    fireEvent.keyDown(handle, { key: 'ArrowUp', altKey: true })
    expect(onMove).toHaveBeenCalledWith(1, 0, 'b')
    fireEvent.keyDown(handle, { key: 'ArrowDown', altKey: true })
    expect(onMove).toHaveBeenCalledWith(1, 2, 'b')
    fireEvent.keyDown(handle, { key: 'ArrowDown' })
    expect(onMove).toHaveBeenCalledTimes(2)
    expect(screen.getByRole('status').textContent).toBe('Moved to position 3 of 3.')
  })

  it('moves a dragged row onto the row it is dropped on', () => {
    const onMove = vi.fn()
    render(<ReorderList label="Docs" items={items} onMove={onMove} />)
    const row = screen.getByText('Alpha').closest('li')!
    fireEvent.dragStart(row, { dataTransfer: { setData: () => undefined, effectAllowed: '' } })
    const target = screen.getByText('Gamma').closest('li')!
    fireEvent.dragOver(target)
    fireEvent.drop(target)
    expect(onMove).toHaveBeenCalledWith(0, 2, 'a')
  })

  it('is read-only without onMove and says so when empty', () => {
    const { rerender } = render(<ReorderList label="Docs" items={items} />)
    expect(screen.queryByRole('button', { name: /Move/ })).toBeNull()
    rerender(<ReorderList label="Docs" items={[]} empty="Nothing here." />)
    expect(screen.getByText('Nothing here.')).toBeTruthy()
  })
})
