import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { DebouncedSearchInput } from './DebouncedSearchInput'

afterEach(() => vi.useRealTimers())

describe('DebouncedSearchInput', () => {
  it('commits the trimmed text once typing pauses, not on every keystroke', () => {
    vi.useFakeTimers()
    const onCommit = vi.fn()
    render(
      <DebouncedSearchInput q={undefined} label="Search" placeholder="Find" onCommit={onCommit} />,
    )
    const box = screen.getByRole('searchbox', { name: 'Search' })
    fireEvent.change(box, { target: { value: 'rev' } })
    act(() => vi.advanceTimersByTime(100))
    fireEvent.change(box, { target: { value: ' revenue ' } })
    act(() => vi.advanceTimersByTime(299))
    expect(onCommit).not.toHaveBeenCalled()
    act(() => vi.advanceTimersByTime(1))
    expect(onCommit).toHaveBeenCalledExactlyOnceWith('revenue')
  })

  it('follows a query changed from outside', () => {
    const { rerender } = render(
      <DebouncedSearchInput q="old" label="Search" placeholder="Find" onCommit={() => {}} />,
    )
    rerender(<DebouncedSearchInput q="new" label="Search" placeholder="Find" onCommit={() => {}} />)
    expect(screen.getByRole('searchbox')).toHaveValue('new')
  })
})
