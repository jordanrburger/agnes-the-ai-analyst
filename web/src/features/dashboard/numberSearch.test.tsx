import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { NumberSearch } from './Tiles'

describe('Find a number', () => {
  it('opens from the icon into a focused field and closes back to the icon on Escape', () => {
    render(<NumberSearch q="" onCommit={vi.fn()} />)
    fireEvent.click(screen.getByRole('button', { name: 'Find a number' }))
    const field = screen.getByRole('searchbox', { name: 'Find a number' })
    expect(field).toHaveFocus()
    fireEvent.keyDown(field, { key: 'Escape' })
    expect(screen.queryByRole('searchbox')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Find a number' })).toHaveFocus()
  })

  it('stays open while it holds a search, and Escape clears the search first', () => {
    const onCommit = vi.fn()
    render(<NumberSearch q="churn" onCommit={onCommit} />)
    const field = screen.getByRole('searchbox', { name: 'Find a number' })
    expect(field).toHaveValue('churn')
    fireEvent.keyDown(field, { key: 'Escape' })
    expect(onCommit).toHaveBeenCalledWith('')
    expect(screen.getByRole('searchbox')).toBeInTheDocument()
  })

  it('clears text typed a moment ago when Escape comes before the search runs', () => {
    vi.useFakeTimers()
    const onCommit = vi.fn()
    render(<NumberSearch q="" onCommit={onCommit} />)
    fireEvent.click(screen.getByRole('button', { name: 'Find a number' }))
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'chu' } })
    fireEvent.keyDown(screen.getByRole('searchbox'), { key: 'Escape' })
    vi.advanceTimersByTime(1000)
    expect(onCommit).not.toHaveBeenCalledWith('chu')
    expect(screen.getByRole('searchbox')).toHaveValue('')
    vi.useRealTimers()
  })

  it('does not take focus when Home opens with a search already in place', () => {
    render(<NumberSearch q="churn" onCommit={vi.fn()} />)
    expect(screen.getByRole('searchbox')).not.toHaveFocus()
  })
})
