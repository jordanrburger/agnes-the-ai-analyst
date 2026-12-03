import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { stepTitles } from './present'
import { REFUSED_WORD, refusalMark } from './runs'
import { answeredNotOk, runMenu, runName } from './RunStrip'
import { TaskAnswerForm } from './TaskAnswerForm'
import type { Definition, WorkflowRun, WorkflowTask } from './types'

const run = (id: string, startedAt: string, mode = 'live'): WorkflowRun =>
  ({
    id,
    mode,
    state: 'succeeded',
    started_at: startedAt,
    created_at: startedAt,
    definition_version: 1,
  }) as unknown as WorkflowRun

describe('a refused approval step', () => {
  it('reads Refused in the step list, as Handoffs does', () => {
    expect(
      refusalMark({ state: 'failed', approval: { outcome: 'denied', reason: 'no' } } as never),
    ).toEqual({ tone: 'failed', label: REFUSED_WORD })
    expect(refusalMark({ state: 'failed', approval: { outcome: 'approved' } } as never)).toBeNull()
  })
})

describe('a run answered Not OK', () => {
  it('says so with the step', () => {
    const steps = [
      {
        state: 'succeeded',
        step_path: 'ask',
        branch: '',
        iteration: 0,
        output: { decision: 'Reject: too risky' },
      },
    ]
    expect(answeredNotOk(steps)).toBe('Rejected at Ask: too risky, the run went on')
    expect(answeredNotOk([{ ...steps[0], output: { decision: 'OK' } }])).toBeNull()
  })
})

describe('the run picker', () => {
  const now = new Date('2026-12-02T10:00:00Z')

  it('names a run older than a week by its date', () => {
    const old = run('wfr_a', '2026-11-24T12:41:00Z')
    const fresh = run('wfr_b', '2026-12-01T12:41:00Z')
    expect(runName(old, now)).not.toMatch(/Tue/)
    expect(runName(fresh, now)).toMatch(/Tue/)
  })

  it('keeps All runs as the last entry, apart from the runs', () => {
    const items = runMenu(
      {
        runs: [run('wfr_a', '2026-12-01T12:41:00Z')],
        runHref: (id) => `/r/${id}`,
        allRunsHref: '/all',
      },
      'wfr_a',
      now,
    )
    expect(items[items.length - 1]?.label).toBe('All runs')
  })
})

describe('a step that runs an app job', () => {
  it('is named by the job and the app, not by its id', () => {
    const definition = {
      workflow: 'w',
      trigger: { manual: {} },
      do: [{ run_job: { call: 'app.run_job', input: { app: 'demo', job: 'sync' } } }],
    } as unknown as Definition
    expect(stepTitles(definition, new Map([['demo', 'Workflow demo sync']])).get('run_job')).toBe(
      'Runs sync of Workflow demo sync',
    )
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
