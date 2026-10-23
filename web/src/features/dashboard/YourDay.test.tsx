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
    expect(screen.getByText('Google Calendar is connected')).toBeTruthy()
    expect(screen.getByText('Linear is connected')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Ask about today’s meetings' })).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Ask about my open issues' })).toBeTruthy()
    expect(screen.queryByRole('link', { name: 'Manage connection' })).toBeNull()
  })

  it('links to the connection when there is one to open', () => {
    const group = connected('task')
    render(<TasksCard group={{ ...group, source: { ...group.source, connectHref: '/plugins' } }} />)
    expect(screen.getByRole('link', { name: 'Manage connection' }).getAttribute('href')).toBe(
      '/plugins',
    )
  })
})
