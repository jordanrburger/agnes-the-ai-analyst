import { describe, expect, it } from 'vitest'
import { taskFact } from './rowFacts'
import { stageWord, taskSections, type Task } from './tasks'

const now = new Date('2026-10-30T10:00:00+01:00')
const source = { id: 'linear', name: 'Linear' }
const action = { label: 'Open', href: 'https://linear.app/x' }
const daysAgo = (days: number) => new Date(now.getTime() - days * 86_400_000).toISOString()

const task = (id: string, over: Partial<Task> = {}): Task => ({
  kind: 'task',
  id,
  title: id,
  status: 'todo',
  stage: 'todo',
  action,
  source,
  ...over,
})

describe('the Tasks card', () => {
  it('puts what is yours to move first and what waits on review apart', () => {
    const items = [
      task('review-new', { stage: 'in_review', updatedAt: daysAgo(1) }),
      task('todo-low', { priority: 4 }),
      task('todo-high', { priority: 2 }),
      task('doing', { stage: 'in_progress', status: 'in_progress' }),
      task('overdue', { due: daysAgo(2) }),
      task('blocked', { stage: 'blocked', status: 'blocked' }),
      task('review-old', { stage: 'in_review', updatedAt: daysAgo(9) }),
    ]
    const [move, review] = taskSections(items, now)
    expect(move?.key).toBe('move')
    expect(move?.items.map((t) => t.id)).toEqual([
      'blocked',
      'overdue',
      'doing',
      'todo-high',
      'todo-low',
    ])
    expect(review?.key).toBe('review')
    expect(review?.items.map((t) => t.id)).toEqual(['review-old', 'review-new'])
  })

  it('leaves out a section with nothing in it', () => {
    expect(taskSections([task('a')], now).map((s) => s.key)).toEqual(['move'])
    expect(taskSections([], now)).toEqual([])
  })

  it('names the stage the way Linear does when it can', () => {
    expect(stageWord(task('a', { stage: 'in_review', stageName: 'Code Review' }))).toBe(
      'Code Review',
    )
    expect(stageWord(task('a', { stage: 'in_progress' }))).toBe('In progress')
  })

  it('nudges about work that went quiet, and only about started work', () => {
    const quiet = task('a', { stage: 'in_progress', status: 'in_progress', updatedAt: daysAgo(17) })
    expect(taskFact(quiet, now)?.label).toBe('No update in 17 days')
    const waiting = task('b', { stage: 'in_review', updatedAt: daysAgo(8) })
    expect(taskFact(waiting, now)?.label).toBe('No update in 8 days')
    expect(taskFact(task('c', { updatedAt: daysAgo(40) }), now)).toBeNull()
    expect(taskFact({ ...quiet, updatedAt: daysAgo(3) }, now)).toBeNull()
  })
})
