import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { TasksCard, TodayCard } from './YourDay'
import type { DayGroup } from './dayModel'

const connected = (kind: 'meeting' | 'task'): DayGroup => ({
  kind,
  source: { id: kind, name: kind === 'meeting' ? 'Google Calendar' : 'Linear' },
  state: 'ready',
  items: [],
})

describe('a connected calendar or Linear with nothing to read yet', () => {
  it('says it is connected instead of claiming the day or the task list is empty', () => {
    render(
      <>
        <TodayCard runs={[]} groups={[connected('meeting')]} />
        <TasksCard group={connected('task')} />
      </>,
    )
    expect(screen.queryByText('Your day is clear')).toBeNull()
    expect(screen.getByText('Connected. Your meetings will show here soon.')).toBeTruthy()
    expect(screen.getByText('Connected. Your issues will show here soon.')).toBeTruthy()
  })
})
