import { describe, expect, it } from 'vitest'
import { diagramModel } from '../diagram'
import type { WorkflowCheck } from '../types'
import { readinessByStep, withReadinessMarks } from './readinessMarks'

const check = (status: string, steps: string[]): WorkflowCheck => ({
  code: 'consent_missing',
  kind: 'consent',
  message: 'No consent',
  path: 'do',
  status,
  fix_url: '',
  steps: steps.map((id) => ({ id, label: id })),
})

describe('readiness marks', () => {
  const model = diagramModel({
    workflow: 'w',
    do: [{ send: { call: 'send_email', input: {} } }, { other: { call: 'send_email', input: {} } }],
  })

  it('marks only the steps a red check lists, on top of editor problems', () => {
    const byStep = readinessByStep([check('red', ['send']), check('green', ['other'])])
    expect([...byStep.keys()]).toEqual(['send'])
    const node = [...model.info].find(([, meta]) => meta.stepKey === 'send')![0]
    const marks = withReadinessMarks(model, { [node]: { count: 1, label: '1 problem' } }, byStep)
    expect(marks[node]).toEqual({ count: 2, label: '2 problems' })
    expect(Object.keys(marks)).toEqual([node])
  })

  it('falls back to the step named in the check path when the check lists no steps', () => {
    const budget = { ...check('red', []), code: 'step_budget_exceeds_run', path: 'do.other.budget' }
    expect([...readinessByStep([budget, { ...check('red', []), path: 'trigger' }]).keys()]).toEqual(
      ['other'],
    )
  })
})
