import { describe, expect, it } from 'vitest'
import { taskSectionTitle } from './taskPage'
import type { WorkflowTask } from './types'

const task = (fields: Partial<WorkflowTask>) =>
  ({ state: 'open', can_answer: true, escalation: null, ...fields }) as WorkflowTask

const escalated = {
  mode: 'add',
  escalated_at: null,
  first_person: 'Dana Novak',
  second_person: 'Bo Lindqvist',
  yours: false,
} as WorkflowTask['escalation']

describe('taskSectionTitle', () => {
  it('calls an answer yours only when nobody else could have given it', () => {
    expect(taskSectionTitle(task({ state: 'answered' }))).toBe('Your answer')
    expect(taskSectionTitle(task({ state: 'answered', escalation: escalated }))).toBe('Answer')
    expect(taskSectionTitle(task({ state: 'open' }))).toBe('Your answer')
  })

  it('keeps Message and Question as they were', () => {
    expect(taskSectionTitle(task({ state: 'delivered' }))).toBe('Message')
    expect(taskSectionTitle(task({ state: 'open', can_answer: false }))).toBe('Question')
  })
})
