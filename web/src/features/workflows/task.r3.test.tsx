import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { TaskAnswerForm } from './TaskAnswerForm'
import { taskPartsOf } from './taskAnswer'
import type { WorkflowTask } from './types'

function task(parts: unknown): WorkflowTask {
  return {
    id: 'wht_1',
    step: 'check',
    task: 'Check the published page.',
    task_parts: parts,
    answer_schema: {
      type: 'object',
      properties: { answer: { type: 'string' } },
      required: ['answer'],
    },
    created_at: '2026-12-01T09:00:00Z',
    expires_at: null,
    test_run: false,
  } as unknown as WorkflowTask
}

describe('a question value whose label starts with a sentence', () => {
  it('shows the sentence as text and keeps only the last phrase as the label', () => {
    expect(taskPartsOf([{ label: 'Check the published page. Risks found', value: '1' }])).toEqual([
      { text: 'Check the published page.' },
      { label: 'Risks found', value: '1' },
    ])
  })

  it('keeps a plain label as it is', () => {
    expect(taskPartsOf([{ label: 'Risks found', value: '1' }])).toEqual([
      { label: 'Risks found', value: '1' },
    ])
  })
})

describe('the values a question shows', () => {
  it('puts a long label above its value', () => {
    render(
      <TaskAnswerForm
        task={task([{ label: 'Risks found on the published page', value: '1' }])}
        busy={false}
        problem={undefined}
        onAnswer={() => undefined}
      />,
    )
    const list = screen.getByRole('definition').closest('dl')
    expect(list?.dataset.layout).toBe('stacked')
  })

  it('keeps short labels beside short values', () => {
    render(
      <TaskAnswerForm
        task={task([{ label: 'Risks', value: '1' }])}
        busy={false}
        problem={undefined}
        onAnswer={() => undefined}
      />,
    )
    const list = screen.getByRole('definition').closest('dl')
    expect(list?.dataset.layout).toBe('properties')
  })
})
