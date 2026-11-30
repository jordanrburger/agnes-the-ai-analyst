import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { WeekTimeline } from './WeekTimeline'

const lanes = [
  {
    key: 'a',
    name: 'Close checker',
    avatar: null,
    dots: [
      { key: 'a1', share: 0.1, mark: 'done' as const, label: 'Mon, finished', hint: 'Mon' },
      { key: 'a2', share: 0.3, mark: 'report' as const, label: 'Tue, reported', hint: 'Tue' },
    ],
  },
  {
    key: 'b',
    name: 'Churn watch',
    avatar: null,
    dots: [{ key: 'b1', share: 0.4, mark: 'needs' as const, label: 'Wed, stopped', hint: 'Wed' }],
  },
]

describe('WeekTimeline', () => {
  it('is one tab stop, and the arrow keys move between runs across agents', () => {
    const onPick = vi.fn()
    render(
      <WeekTimeline
        label="This week"
        facts={[]}
        legend={[]}
        today={2}
        now={0.4}
        lanes={lanes}
        picked="a2"
        onPick={onPick}
      />,
    )
    const tabbable = screen
      .getAllByRole('button')
      .filter((button) => button.getAttribute('tabindex') === '0')
    expect(tabbable.map((button) => button.getAttribute('aria-label'))).toEqual(['Tue, reported'])
    fireEvent.keyDown(screen.getByRole('button', { name: 'Tue, reported' }), { key: 'ArrowRight' })
    expect(onPick).toHaveBeenCalledWith('b1')
  })
})
