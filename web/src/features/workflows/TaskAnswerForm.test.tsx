import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import userEvent from '@testing-library/user-event'
import { TaskAnswerForm } from './TaskAnswerForm'
import type { WorkflowTask } from './types'
import { firstMissing, missingText, buildAnswer, decisionOf, taskFields } from './taskAnswer'

describe('a free-text approval step', () => {
  const task = {
    id: 'wht_1',
    step: 'ok_intake',
    task: 'Is the intake fine?',
    task_parts: null,
    answer_schema: {
      type: 'object',
      properties: { answer: { type: 'string' } },
      required: ['answer'],
    },
    created_at: '2026-12-01T09:00:00Z',
    expires_at: null,
    test_run: false,
  } as unknown as WorkflowTask

  it('shows the note field open, with OK and Not OK beside it', () => {
    render(
      <TaskAnswerForm task={task} busy={false} problem={undefined} onAnswer={() => undefined} />,
    )
    expect(screen.getByLabelText('Note (optional)')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'OK' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Not OK' })).toBeInTheDocument()
    expect(screen.queryByText('Add a note')).toBeNull()
  })
})

describe('a free-text answer', () => {
  const fields = [
    { name: 'answer', label: 'Answer', kind: 'text', required: true, hint: '' },
  ] as never

  it('asks for text in plain words and holds the button until there is some', () => {
    const missing = firstMissing(fields, { answer: '' })
    expect(missing).toBeDefined()
    expect(missingText(missing as never)).toBe('Write an answer first.')
    expect(firstMissing(fields, { answer: 'yes' })).toBeUndefined()
    expect(buildAnswer(fields, { answer: '' })).toMatchObject({
      problem: 'Write an answer first.',
    })
  })
})

describe('the yes/no card on the last step', () => {
  const task = {
    id: 't',
    step: 'ok_to_pass_on',
    task: 'OK to pass on?',
    answer_schema: {
      type: 'object',
      properties: { answer: { type: 'string' } },
      required: ['answer'],
    },
    created_at: '2026-12-01T09:00:00Z',
    expires_at: null,
    test_run: false,
  } as unknown as WorkflowTask

  it('says the answer ends the run', () => {
    render(
      <TaskAnswerForm task={task} busy={false} problem={undefined} final onAnswer={() => {}} />,
    )
    expect(screen.getByText('Your answer ends the run.')).toBeTruthy()
  })

  it('says it goes to the next step otherwise', () => {
    render(<TaskAnswerForm task={task} busy={false} problem={undefined} onAnswer={() => {}} />)
    expect(screen.getByText(/goes to the next step/)).toBeTruthy()
  })
})

describe('the note above Approve and Reject', () => {
  const task = {
    id: 'wht_1',
    step: 'approve_reply',
    task: 'Check the reply.',
    answer_schema: {
      type: 'object',
      properties: {
        approved: { type: 'boolean' },
        final_reply: { type: 'string', title: 'Reply to the customer' },
      },
      required: ['approved'],
    },
    created_at: '2026-12-01T09:00:00Z',
    expires_at: '2026-12-02T09:00:00Z',
    test_run: false,
  } as unknown as WorkflowTask

  it('is labelled by the schema field', async () => {
    expect(decisionOf(taskFields(task.answer_schema), task.step)?.noteLabel).toBe(
      'Reply to the customer',
    )
    render(
      <TaskAnswerForm task={task} busy={false} problem={undefined} onAnswer={() => undefined} />,
    )
    await userEvent.click(screen.getByRole('button', { name: 'Add a note' }))
    expect(screen.getByLabelText('Reply to the customer (optional)')).toBeTruthy()
  })

  it('says the answer ends the run on the last step, and goes on otherwise', () => {
    const named = {
      ...task,
      step: 'approve_reply',
      answer_schema: {
        type: 'object',
        properties: { answer: { type: 'string' } },
        required: ['answer'],
      },
    } as unknown as WorkflowTask
    const { rerender } = render(
      <TaskAnswerForm
        task={named}
        busy={false}
        problem={undefined}
        final
        onAnswer={() => undefined}
      />,
    )
    expect(screen.getByText('Your answer ends the run.')).toBeTruthy()
    rerender(
      <TaskAnswerForm task={named} busy={false} problem={undefined} onAnswer={() => undefined} />,
    )
    expect(screen.getByText(/goes to the next step/)).toBeTruthy()
  })
})
