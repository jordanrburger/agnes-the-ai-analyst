import { fireEvent, screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { buildAnswer, initialValues, taskFields } from './taskAnswer'
import { TASKS_CAP } from './keys'
import { WF_ID } from './testing/fixtures'
import { bodyOf, json, renderAt, requestsTo, stubFetch } from './testing/harness'

vi.mock('./keys', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./keys')>()),
  TASKS_CAP: 8,
}))
vi.mock('../../patterns/ProseBlocks', () => ({
  DiagramFigure: ({ source }: { source: string }) => <pre>{source}</pre>,
}))

stubFetch()

const TAB = `/workflows/${WF_ID}?tab=approvals`
const SCHEMA = {
  type: 'object',
  properties: {
    verdict: { type: 'string', enum: ['yes', 'no'] },
    note: { type: 'string' },
    count: { type: 'integer' },
  },
  required: ['verdict', 'count'],
}
const TASK = {
  id: 'wht-1',
  artifact_id: WF_ID,
  run_id: 'run-1',
  step: 'ask_branch',
  task: 'Does the branch agree with the plan?',
  answer_schema: SCHEMA,
  test_run: false,
  expires_at: '2030-01-01T00:00:00Z',
  created_at: '2029-12-30T00:00:00Z',
}

describe('Workflow tasks', () => {
  it('builds an answer from the declared fields and refuses a missing required one', () => {
    const fields = taskFields(SCHEMA)
    expect(buildAnswer(fields, { verdict: '', note: '', count: '' })).toEqual({
      problem: 'Verdict needs an answer.',
      field: 'verdict',
    })
    expect(buildAnswer(fields, { verdict: 'yes', note: '', count: '2.5' })).toEqual({
      problem: 'Count must be a whole number.',
      field: 'count',
    })
    expect(buildAnswer(fields, { verdict: 'yes', note: '', count: '3' })).toEqual({
      answer: { verdict: 'yes', count: 3 },
    })
  })

  it('leaves an optional yes/no field out until it is answered', () => {
    const fields = taskFields({
      type: 'object',
      properties: { urgent: { type: 'boolean' }, agreed: { type: 'boolean' } },
      required: ['agreed'],
    })
    expect(initialValues(fields)).toEqual({ urgent: '', agreed: false })
    expect(buildAnswer(fields, { urgent: '', agreed: false })).toEqual({
      answer: { agreed: false },
    })
    expect(buildAnswer(fields, { urgent: 'no', agreed: true })).toEqual({
      answer: { urgent: false, agreed: true },
    })
  })

  it('offers a filter once more than six questions wait', async () => {
    const many = Array.from({ length: 7 }, (_, n) => ({
      ...TASK,
      id: `wht-${n}`,
      step: `step_${n}`,
      task: `Question number ${n}`,
    }))
    renderAt(TAB, { 'GET /api/workflow-tasks': () => json({ data: many }) })
    expect(await screen.findByRole('searchbox', { name: 'Filter questions' })).toBeInTheDocument()
  })

  it('asks the server to filter once the list is cut off at its limit', async () => {
    const many = Array.from({ length: TASKS_CAP }, (_, n) => ({
      ...TASK,
      id: `wht-${n}`,
      step: `step_${n}`,
      task: `Question number ${n}`,
    }))
    renderAt(TAB, { 'GET /api/workflow-tasks': () => json({ data: many }) })
    const box = await screen.findByRole('searchbox', { name: 'Filter questions' })
    fireEvent.change(box, { target: { value: 'budget' } })
    await waitFor(() =>
      expect(
        requestsTo('GET', '/api/workflow-tasks').some(
          (r) => new URL(r.url).searchParams.get('q') === 'budget',
        ),
      ).toBe(true),
    )
  })

  it('keeps the filter and says so when nothing matches', async () => {
    const many = Array.from({ length: TASKS_CAP }, (_, n) => ({
      ...TASK,
      id: `wht-${n}`,
      step: `step_${n}`,
      task: `Question number ${n}`,
    }))
    renderAt(TAB, {
      'GET /api/workflow-tasks': (req) =>
        json({ data: new URL(req.url).searchParams.get('q') ? [] : many }),
    })
    const box = await screen.findByRole('searchbox', { name: 'Filter questions' })
    fireEvent.change(box, { target: { value: 'nothing like this' } })
    await waitFor(() => expect(document.querySelector('[data-state-kind="empty"]')).not.toBeNull())
    expect(screen.getByRole('searchbox', { name: 'Filter questions' })).toBeInTheDocument()
  })

  it('shows the question and sends the answer', async () => {
    const plain = {
      ...TASK,
      answer_schema: {
        type: 'object',
        properties: { answer: { type: 'string' } },
        required: ['answer'],
      },
    }
    renderAt(TAB, {
      'GET /api/workflow-tasks': () => json({ data: [plain] }),
      'POST /api/workflow-tasks/wht-1/answer': () =>
        json({ id: 'wht-1', state: 'answered', answered_at: null }),
    })
    expect(await screen.findByText('Does the branch agree with the plan?')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Send answer' }))
    expect(await screen.findByText('Answer needs an answer.')).toBeInTheDocument()
    expect(requestsTo('POST', '/api/workflow-tasks/wht-1/answer')).toHaveLength(0)
    fireEvent.change(screen.getByLabelText('Answer'), { target: { value: 'Yes, it agrees' } })
    expect(screen.queryByText('Answer needs an answer.')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Send answer' }))
    await waitFor(() =>
      expect(requestsTo('POST', '/api/workflow-tasks/wht-1/answer')).toHaveLength(1),
    )
    expect(await bodyOf('POST', '/api/workflow-tasks/wht-1/answer')).toEqual({
      answer: { answer: 'Yes, it agrees' },
    })
  })
  it('marks a required choice left empty and moves to it instead of sending nothing', async () => {
    renderAt(TAB, { 'GET /api/workflow-tasks': () => json({ data: [TASK] }) })
    expect(await screen.findByText('Does the branch agree with the plan?')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Send answer' }))
    expect(await screen.findByText('Verdict needs an answer.')).toBeInTheDocument()
    const verdict = screen.getByLabelText('Verdict')
    expect(verdict).toHaveAttribute('aria-invalid', 'true')
    await waitFor(() => expect(verdict).toHaveFocus())
    expect(requestsTo('POST', '/api/workflow-tasks/wht-1/answer')).toHaveLength(0)
  })
  it('shows the task as Markdown, not raw text, and refreshes the workflow after an answer', async () => {
    const marked = {
      ...TASK,
      task: 'Please **check** the brief',
      answer_schema: {
        type: 'object',
        properties: { answer: { type: 'string' } },
        required: ['answer'],
      },
    }
    renderAt(TAB, {
      'GET /api/workflow-tasks': () => json({ data: [marked] }),
      'POST /api/workflow-tasks/wht-1/answer': () =>
        json({ id: 'wht-1', state: 'answered', answered_at: null }),
    })
    const bold = await screen.findByText('check')
    expect(bold.tagName).toBe('STRONG')
    expect(screen.queryByText(/\*\*check\*\*/)).not.toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Answer'), { target: { value: 'Looks right' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send answer' }))
    await waitFor(() =>
      expect(requestsTo('POST', '/api/workflow-tasks/wht-1/answer')).toHaveLength(1),
    )
    await waitFor(() =>
      expect(requestsTo('GET', `/api/workflows/${WF_ID}`).length).toBeGreaterThan(1),
    )
  })
})
