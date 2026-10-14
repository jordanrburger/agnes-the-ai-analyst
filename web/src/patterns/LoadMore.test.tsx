import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { LoadMore } from './LoadMore'

describe('LoadMore', () => {
  it('loads the next batch and says how many rows are shown', () => {
    const onLoad = vi.fn()
    render(<LoadMore hasMore onLoad={onLoad} shown={{ count: 1200, noun: 'events' }} />)
    fireEvent.click(screen.getByRole('button', { name: 'Load more' }))
    expect(onLoad).toHaveBeenCalledOnce()
    expect(screen.getByRole('status').textContent).toBe('1,200 events shown')
  })

  it('disables the button while a batch loads and hides it at the end', () => {
    const { rerender } = render(<LoadMore hasMore busy onLoad={() => {}} />)
    expect(screen.getByRole('button', { name: 'Loading more…' })).toHaveProperty('disabled', true)
    rerender(<LoadMore hasMore={false} onLoad={() => {}} />)
    expect(screen.queryByRole('button')).toBeNull()
  })
})
