import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { TimeRange } from './TimeRange'

const OPTIONS = [
  { value: '24h', label: '24h', title: 'Last 24 hours' },
  { value: '7d', label: '7d', title: 'Last 7 days' },
]

describe('TimeRange', () => {
  it('reports the picked range and never clears the active one', async () => {
    const onChange = vi.fn()
    render(<TimeRange value="7d" options={OPTIONS} onChange={onChange} />)
    expect(screen.getByRole('radiogroup', { name: 'Time range' })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('radio', { name: 'Last 7 days' }))
    expect(onChange).not.toHaveBeenCalled()
    await userEvent.click(screen.getByRole('radio', { name: 'Last 24 hours' }))
    expect(onChange).toHaveBeenCalledWith('24h')
  })
})
