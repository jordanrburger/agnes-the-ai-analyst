import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { diagramModel, overlayFor } from './diagram'
import { runOutcome, answeredNotOk, RunStatus, runSentence } from './RunStrip'
import { StepAnswer } from './RunDetail'
import { overlayStatuses } from './RunOverlay'
import {
  runFailure,
  plainRunError,
  runRowNote,
  approvalCause,
  rejectedWord,
  pathFacts,
  rerunProblemText,
  stepMark,
  plainReason,
  REFUSED_WORD,
  refusalMark,
  NOT_ANSWERED,
  rejectedAt,
  QUEUED_LINE,
  rawError,
} from './runs'
import type { WorkflowRun, WorkflowListItem, Definition, RunStep, WorkflowRunDetail } from './types'
import { LastRun } from './columns'
import { decisionAnswer, decisionOf, personAnswer, personDecisionAnswer } from './taskAnswer'
import { RUN_LIVE, RUN_LIVE_DETAIL } from './testing/fixtures'
import { step } from './testing/runSteps'
import { handoffState, outputSummary, resultLine } from './passes'
import { StepCardHead } from './StepCardHead'
import { orderWaiting } from './runPick'
import { unansweredSteps } from './unanswered'

const runWith = (over: Partial<WorkflowRun>): WorkflowRun =>
  ({ ...RUN_LIVE, ...over }) as WorkflowRun

const free = [{ name: 'answer', kind: 'text', required: true, choices: [] }] as never

const ASKING: Definition = {
  workflow: 'w',
  trigger: { schedule: 'every 3h' },
  do: [
    { read: { agent: 'reviewer', task: 'Read' } },
    { ask: { human: 'dana@example.com', task: 'Decide' } },
  ],
}

const stepIn = (path: string, state: string, extra: Partial<RunStep> = {}): RunStep => ({
  id: `s-${path}`,
  run_id: 'r',
  step_path: path,
  branch: '',
  iteration: 0,
  state,
  attempts: 1,
  max_attempts: 1,
  decision: null,
  output: null,
  started_at: null,
  finished_at: null,
  ...extra,
})

describe('a rejected run', () => {
  it('says Rejected with the note only when the run itself ended rejected', () => {
    const refused = runWith({ state: 'rejected' })
    expect(
      runOutcome(refused, [
        { state: 'failed', approval: { outcome: 'denied', reason: 'Risks section is too vague' } },
      ]),
    ).toBe('Rejected: Risks section is too vague')
    const went = runWith({ state: 'succeeded' })
    expect(runOutcome(went, [{ state: 'succeeded', output: { answer: 'Rejected' } }])).toBeNull()
  })

  it('draws the refused step as stopped, not as failed', () => {
    const model = diagramModel({
      goal: 'x',
      do: [{ save: { agent: 'a', approval: { by: 'user' } } }],
    } as never)
    const key = [...model.info.values()].find((meta) => meta.stepKey)?.stepKey ?? 'save'
    const statuses = overlayStatuses(
      model,
      [
        {
          id: 's1',
          run_id: 'r1',
          step_path: key,
          branch: '',
          state: 'failed',
          decision: null,
          approval: { outcome: 'denied', reason: 'no', decided_by_name: 'Admin' },
        } as never,
      ],
      true,
    )
    const tones = Object.values(statuses).map((status) => status.tone)
    expect(tones).not.toContain('failed')
  })
})

describe('a failed run that reached its budget', () => {
  it('reads the same short reason the runs list gives', () => {
    const detail = {
      run: runWith({
        state: 'failed',
        error: 'step a: the workflow budget cannot cover this step',
      }),
      steps: [],
      console: null,
    }
    expect(runFailure(detail as never).reason).toBe('It reached its budget.')
  })
})

describe('a stopped run note', () => {
  it('keeps the server words and reads as a sentence', () => {
    expect(plainRunError('an agent step needs an output_schema to run')).toBe(
      'An agent step needs an output schema to run',
    )
  })
})

describe('a rejected run', () => {
  it('says Rejected on its row and its list card', () => {
    expect(runRowNote({ state: 'rejected' })).toBe('Rejected')
    render(
      <LastRun
        row={
          {
            active_version: 1,
            last_run: { status: 'rejected', finished_at: '2026-11-01T10:00:00Z' },
          } as unknown as WorkflowListItem
        }
      />,
    )
    expect(screen.getByText('Rejected')).toBeInTheDocument()
  })
})

describe('a person step answered with OK or Not OK', () => {
  it('stores the answers saved workflows branch on', () => {
    const decision = {
      field: 'answer',
      kind: 'named',
      choices: [],
      note: undefined,
      noteRequired: false,
    } as const
    expect(decisionAnswer(decision, true, '')).toEqual({ answer: 'Approved' })
    expect(decisionAnswer(decision, false, 'No')).toEqual({ answer: 'Rejected: No' })
  })
})

describe('run words', () => {
  it('orders the waiting runs live before test, newest first', () => {
    const run = (id: string, mode: string, at: string) => ({
      id,
      mode,
      created_at: at,
      started_at: at,
    })
    const runs = [
      run('a', 'test', '2026-11-30T10:00:00Z'),
      run('b', 'live', '2026-11-29T10:00:00Z'),
      run('c', 'live', '2026-11-30T09:00:00Z'),
    ]
    expect(orderWaiting(['a', 'b', 'c'], runs)).toEqual(['c', 'b', 'a'])
  })

  it('names a rejected run with its reason', () => {
    expect(rejectedWord('Risks section is too vague.')).toBe('Rejected: Risks section is too vague')
    expect(rejectedWord(null)).toBe('Rejected')
    expect(runRowNote({ state: 'rejected', failure_reason: 'Too vague' })).toBe(
      'Rejected: Too vague',
    )
  })

  it('ends a refusal reason with a full stop', () => {
    const text = approvalCause(
      {
        outcome: 'denied',
        decided_via: 'user',
        decided_by_name: 'Admin',
        agent_slug: null,
        reason: 'Risks section is too vague',
        decided_at: null,
      },
      'Save the page',
    )
    expect(text).toBe("Admin refused the approval of 'Save the page': Risks section is too vague.")
  })

  it('never shows a raw message id', () => {
    expect(
      plainRunError("'AP match': user message msg_63f06654f918 persisted but not delivered"),
    ).toBe("The agent's reply was lost before it reached the step. Run it again.")
  })

  it('reads a query result as a sentence', () => {
    expect(
      outputSummary({
        rows: [{}, {}, {}],
        columns: ['a', 'b'],
        sources: ['x'],
        row_count: 3,
        truncated: false,
      }),
    ).toBe('Returned 3 rows.')
  })
})

describe('run words', () => {
  it('says a session cap in plain words with a next step', () => {
    const text = plainRunError(
      'step read_ticket: concurrency_cap: user a@b.c has 3 active sessions; cap = 3',
    )
    expect(text).toBe('Too many of your sessions were running at once. Try again in a moment.')
  })

  it('says why running again is not offered when no version is active', () => {
    const problem = { code: 'version_changed', message: 'x' }
    expect(rerunProblemText(problem, { active: false, paused: true })).toMatch(/paused/)
    expect(rerunProblemText(problem, { active: false, paused: false })).toMatch(
      /No version is active/,
    )
    expect(rerunProblemText(problem, { active: true, paused: false })).toMatch(
      /Replay it as a test run/,
    )
  })

  it('lists the steps a test run covered in definition order', () => {
    const facts = pathFacts(
      {
        mode: 'test',
        exercised: ['c', 'a', 'b'],
        not_exercised: [],
        simulated_writes: [],
        seeded: [],
        deduped: [],
      } as never,
      new Map([['a', 'First']]),
      ['a', 'b', 'c'],
    )
    expect(facts[0]?.value).toBe('First, B, C')
  })

  it('never reads a machine version number as the result of a step', () => {
    const line = resultLine(step('save', { output: { version: 0 } }))
    expect(line).not.toMatch(/version/i)
  })
})

describe('a failed run in plain words', () => {
  const raw =
    '\'Draft the update\': turn_failed: {"code": "server_restarting", "message": "The chat server is restarting — please resend your last message.", "session_id": "chat_6703c", "usage": {"input": 0}}'

  it('maps a known turn failure code', () => {
    expect(plainRunError(raw)).toBe('The chat server was restarting. Run it again.')
  })

  it('uses the message of an unknown code and never prints JSON', () => {
    const text = plainRunError(
      'turn_failed: {"code": "odd", "message": "the model said no — try later"}',
    )
    expect(text).toBe('The model said no. Run it again.')
  })

  it('capitalises a server sentence', () => {
    expect(plainRunError('the workflow budget cannot cover this step')).toBe(
      'The workflow budget cannot cover this step',
    )
  })
})

describe('a person step without an answer shape', () => {
  it('says Approve and Reject when its name says approval', () => {
    const decision = decisionOf(free, 'approve_reply')
    expect(decision?.words).toBe('approve')
    expect(decisionAnswer(decision!, true, '')).toEqual({ answer: 'Approved' })
    expect(decisionAnswer(decision!, false, 'Too vague')).toEqual({ answer: 'Rejected: Too vague' })
  })

  it('says OK and Not OK when its name says ok', () => {
    const decision = decisionOf(free, 'ok_to_pass_on')
    expect(decision?.words).toBe('ok')
    expect(decisionAnswer(decision!, false, '')).toEqual({ answer: 'Rejected' })
  })
})

describe('a failed step in plain words', () => {
  it('maps the shutting down string', () => {
    expect(
      plainRunError(
        "'Sum up progress': the chat server is shutting down; cannot deliver a message",
      ),
    ).toBe('The chat server was restarting. Run it again.')
  })

  it('never shows a raw step id or a job run id', () => {
    const text = plainRunError(
      'step run_job: job run 45879dedc6e24d2fa835583fc9933a80 ended failed (exit code 1)',
    )
    expect(text).not.toMatch(/run_job|45879dedc6e2/)
    expect(text).toContain('exit code 1')
  })
})

describe('plain words in run summaries', () => {
  it('drops exception class names', () => {
    expect(plainReason('the approver could not answer: LLMTruncatedError')).toBe(
      'The approving agent could not answer',
    )
    expect(rejectedWord('the approver could not answer: LLMTruncatedError')).toBe(
      'Rejected: The approving agent could not answer',
    )
    expect(plainRunError('boom: ValueError in step x')).not.toMatch(/ValueError/)
  })

  it('shows the same in a failed row and in the strip outcome', () => {
    expect(runRowNote({ state: 'failed', failure_reason: 'It broke: TimeoutError' })).toBe(
      'It broke',
    )
    const run = { state: 'rejected' } as never
    const steps = [
      {
        approval: {
          outcome: 'unavailable',
          reason: 'the approver could not answer: LLMTruncatedError',
        },
      },
    ]
    expect(runOutcome(run, steps)).toBe('Rejected: The approving agent could not answer')
  })
})

describe('an answered person step', () => {
  it('says the answer once in plain words', () => {
    expect(personAnswer({ answer: 'OK: pass it on' })).toEqual({
      verdict: 'OK',
      note: 'pass it on',
    })
    expect(personAnswer({ decision: 'ok' })).toEqual({ verdict: 'Ok', note: null })
    expect(personAnswer({ answer: 'Looks fine to me' })).toEqual({
      verdict: 'Looks fine to me',
      note: null,
    })
    expect(personAnswer({ answer: 'x', other: 1 })).toBeNull()
  })
})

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
    expect(answeredNotOk(steps)).toBe('Rejected at Ask, the run went on')
    expect(answeredNotOk([{ ...steps[0], output: { decision: 'OK' } }])).toBeNull()
  })
})

describe('a rejected final approval', () => {
  it('is named by the button word the person pressed', () => {
    const step = (decision: string) => [
      {
        state: 'succeeded',
        step_path: 'ask',
        branch: '',
        iteration: 0,
        output: { decision },
      },
    ]
    expect(answeredNotOk(step('Reject: no match'))).toBe('Rejected at Ask, the run went on')
    expect(answeredNotOk(step('Not OK: no match'))).toBe('Not OK at Ask, the run went on')
  })

  it('reads a stored Rejected by the step buttons OK and Not OK', () => {
    const answered = (step_path: string) => [
      {
        state: 'succeeded',
        step_path,
        branch: '',
        iteration: 0,
        output: { answer: 'Rejected: no' },
        answer_schema: FREE_TEXT,
      },
    ]
    const person = (step_path: string) => ({ step_path, answer_schema: FREE_TEXT })
    expect(answeredNotOk(answered('ok_intake'))).toMatch(/^Not OK at /)
    expect(answeredNotOk(answered('approve_reply'))).toMatch(/^Rejected at /)
    expect(personDecisionAnswer({ answer: 'Approved' }, person('ok_intake'))?.verdict).toBe('OK')
    expect(personDecisionAnswer({ answer: 'Approved' }, person('approve_reply'))?.verdict).toBe(
      'Approved',
    )
    expect(personDecisionAnswer({ decision: 'reject' }, person('ok_intake'))?.verdict).toBe(
      'Reject',
    )
  })

  it('leaves an agent step output as its own text', () => {
    const agent = [
      {
        state: 'succeeded',
        step_path: 'ok_check',
        branch: '',
        iteration: 0,
        output: { answer: 'Rejected: No match' },
        answer_schema: null,
        person_step: false,
      },
    ]
    expect(answeredNotOk(agent)).toBeNull()
    expect(personDecisionAnswer(agent[0]!.output, agent[0])).toBeNull()
  })

  it('still names a refusal for a viewer who may not read the design', () => {
    const hidden = [
      {
        state: 'succeeded',
        step_path: 'ok_intake',
        branch: '',
        iteration: 0,
        output: { answer: 'Rejected: Wrong car' },
        answer_schema: null,
        person_step: true,
      },
    ]
    expect(answeredNotOk(hidden)).toMatch(/^Rejected at /)
  })
})

const FREE_TEXT = {
  type: 'object',
  properties: { answer: { type: 'string' } },
  required: ['answer'],
}

describe('an answered person step', () => {
  it('shows the button words, not raw values', () => {
    expect(personDecisionAnswer({ decision: 'redo' })).toEqual({ verdict: 'Redo', note: null })
    expect(personDecisionAnswer({ note: 'Fine', pass_on: true })).toEqual({
      verdict: 'Approve',
      note: 'Fine',
    })
    expect(personDecisionAnswer({ pass_on: false })).toEqual({ verdict: 'Reject', note: null })
    expect(personDecisionAnswer({ rows: [1], more: [2], x: 1 })).toBeNull()
  })
})

describe('a stopped test run', () => {
  it('lists a step it never answered apart from the steps that ran', () => {
    const paths = {
      mode: 'test',
      exercised: ['read', 'ask'],
      not_exercised: [],
      simulated_writes: [],
      seeded: [],
      deduped: [],
    } as never
    const facts = pathFacts(paths, undefined, ['read', 'ask'], ['ask'])
    expect(facts).toEqual([
      { label: 'Ran', value: 'Read' },
      { label: NOT_ANSWERED, value: 'Ask' },
    ])
  })
})

describe('a rejected final approval in the status line', () => {
  const step = (output: Record<string, unknown>) => [
    { state: 'succeeded', step_path: 'ask', branch: '', iteration: 0, output },
  ]

  it('names a flag answer with a note field, like the card does', () => {
    expect(answeredNotOk(step({ approved: false, final_reply: 'No match.' }))).toBe(
      'Rejected at Ask, the run went on',
    )
  })

  it('stays silent for an approval', () => {
    expect(answeredNotOk(step({ approved: true, final_reply: 'Yes.' }))).toBeNull()
  })
})

describe('a stopped test run', () => {
  it('lists the question it was waiting on under Not answered, not Ran', () => {
    const facts = pathFacts(
      { mode: 'test', exercised: ['read', 'ask'] } as never,
      undefined,
      ['read', 'ask'],
      ['ask'],
    )
    expect(facts.find((fact) => fact.label === 'Ran')?.value).toBe('Read')
    expect(facts.find((fact) => fact.label === 'Not answered')?.value).toBe('Ask')
  })
})

describe('a stopped test run', () => {
  it('counts a person step that was stopped while waiting as not answered', () => {
    const steps = [
      stepIn('read', 'succeeded'),
      stepIn('ask', 'failed', { decision: { cancelled: true } }),
    ]
    expect(unansweredSteps(steps, ASKING)).toEqual(['ask'])
  })

  it('does not count a stopped agent step', () => {
    expect(unansweredSteps([stepIn('read', 'failed')], ASKING)).toEqual([])
  })
})

describe('what a step handed over', () => {
  const step = (output: unknown) => ({ output, decision: null }) as unknown as RunStep

  it('reads a simulated approval in button words', () => {
    expect(resultLine(step({ simulated: true, approved: true }))).toBe('Simulated: Approve')
    expect(resultLine(step({ simulated: true, approved: false }))).toBe('Simulated: Reject')
  })

  it('shows an empty agent output field as empty', () => {
    render(
      <StepAnswer
        title="Parts finder"
        rows={[
          { label: 'Supplier', value: '', kind: 'text' },
          { label: 'Catalog page', value: '12', kind: 'text' },
        ]}
      />,
    )
    expect(screen.getByText('empty')).toBeTruthy()
    expect(screen.getByText('12')).toBeTruthy()
  })
})

describe('a rejected approval is worded one way', () => {
  it('names the step and the reason, or the step alone', () => {
    expect(rejectedAt('Approve it', 'Risks section is too vague.')).toBe(
      'Rejected at Approve it: Risks section is too vague',
    )
    expect(rejectedAt('Approve it', null)).toBe('Rejected at Approve it')
    expect(rejectedAt(null, 'Too risky')).toBe('Rejected: Too risky')
  })

  it('reads the same for a run that stopped and for a handled rejection', () => {
    const steps = [
      {
        step_path: 'do[0].ask',
        branch: '',
        iteration: 0,
        state: 'succeeded',
        approval: { outcome: 'rejected', reason: 'Risks section is too vague' },
      },
    ]
    const stopped = runOutcome({ state: 'rejected' } as WorkflowRun, steps)
    expect(stopped).toMatch(/^Rejected at [^:]+$/)
    const handled = answeredNotOk([
      {
        state: 'succeeded',
        step_path: 'do[0].ask',
        branch: '',
        iteration: 0,
        output: { approved: false, note: 'Risks section is too vague' },
      },
    ])
    expect(handled).toBe(`${stopped}, the run went on`)
  })
})

describe('what a step handed over, in button words', () => {
  const step = (output: unknown) => ({ output, decision: null }) as unknown as RunStep

  it('never shows a bare Simulated or a lowercase choice', () => {
    expect(resultLine(step({ simulated: true }))).toBe('Simulated: nothing was changed')
    expect(resultLine(step({ outcome: 'ok' }))).toBe('OK')
  })
})

describe('a rejected approval', () => {
  const detail = (state: string, steps: unknown[]) =>
    ({
      run: { id: 'r', state, trigger_kind: 'manual', mode: 'live' },
      steps,
      console: null,
    }) as unknown as WorkflowRunDetail
  const refused = {
    id: 's1',
    run_id: 'r',
    step_path: 'do[0].save',
    branch: '',
    iteration: 0,
    state: 'rejected',
    approval: {
      outcome: 'rejected',
      reason: 'Too vague',
      decided_via: 'person',
      decided_by_name: 'Dana',
    },
  }

  it('ends the run in a refusal banner when it stopped the run', () => {
    const failure = runFailure(detail('rejected', [refused]))
    expect(failure.heading).toMatch(/Dana refused/)
    expect(failure.reason).not.toMatch(/went on/)
  })

  it('shows the same banner, and says the workflow went on, when it handled the refusal', () => {
    const failure = runFailure(detail('succeeded', [refused]))
    expect(failure.heading).toMatch(/Dana refused/)
    expect(failure.reason).toMatch(/Too vague.*went on its “otherwise” path/)
    const line = runOutcome(
      { state: 'succeeded' } as WorkflowRun,
      [{ ...refused, state: 'succeeded' }] as never,
    )
    expect(line).toMatch(/^Rejected at [^:]+, the run went on$/)
  })

  it('treats a person step answered Reject like a refusal that was handled', () => {
    const steps = [
      {
        id: 's2',
        run_id: 'r',
        step_path: 'do[0].ask',
        branch: '',
        iteration: 0,
        state: 'succeeded',
        output: { approved: false, note: 'Wrong warehouse' },
      },
    ]
    expect(runFailure(detail('succeeded', steps)).reason).toMatch(/Wrong warehouse.*went on/)
    expect(answeredNotOk(steps as never)).toMatch(/, the run went on$/)
  })

  it('treats a plain question answered in text with Rejected like a handled refusal', () => {
    const steps = [
      {
        id: 's3',
        run_id: 'r',
        step_path: 'ask',
        branch: '',
        iteration: 0,
        state: 'succeeded',
        output: { answer: 'Rejected: Wrong car' },
        answer_schema: FREE_TEXT,
      },
    ]
    const failure = runFailure(detail('succeeded', steps))
    expect(failure.heading).toMatch(/was rejected/)
    expect(failure.reason).toMatch(/Wrong car.*went on/)
    expect(failure.reason).not.toMatch(/otherwise/)
  })

  it('says the otherwise path only when a decision of the run took it', () => {
    const asked = {
      id: 's4',
      run_id: 'r',
      step_path: 'ask',
      branch: '',
      iteration: 0,
      state: 'succeeded',
      output: { answer: 'Rejected: Wrong car' },
      answer_schema: FREE_TEXT,
    }
    const routed = (picked: number) => ({
      id: 's5',
      run_id: 'r',
      step_path: 'route',
      branch: '',
      iteration: 0,
      state: 'succeeded',
      decision: { case: picked },
    })
    const definition = {
      workflow: 'w',
      trigger: { manual: true },
      do: [
        { ask: { human: 'dana@example.com', task: 'Which car?' } },
        {
          route: {
            switch: [
              { when: '${ ask.output.answer == "ok" }', do: [{ file: { call: 'agnes.query' } }] },
              { default: [{ fix: { call: 'agnes.query' } }] },
            ],
          },
        },
      ],
    }
    const withRoute = (picked: number) =>
      ({
        run: { id: 'r', state: 'succeeded', trigger_kind: 'manual', mode: 'live' },
        steps: [asked, routed(picked)],
        console: { definition },
      }) as unknown as WorkflowRunDetail
    expect(runFailure(withRoute(1)).reason).toMatch(/otherwise/)
    expect(runFailure(withRoute(0)).reason).not.toMatch(/otherwise/)
  })
})

describe('a choice answer keeps the case of its button', () => {
  it('reads Ok, not OK, for the option ok', () => {
    expect(personDecisionAnswer({ answer: 'ok' })?.verdict).toBe('Ok')
    expect(personDecisionAnswer({ answer: 'OK' })?.verdict).toBe('OK')
  })
})

describe('failed run note', () => {
  const RAW =
    'Long failed. schema_validation_failed: {"code": "schema_validation_failed", "message": "answer is not valid JSON", "session_id": "abc", "usage": {"in": 5}, "raw_answer": "<invoke>"}'
  it('words a schema failure in one sentence and keeps the details apart', () => {
    const found = rawError(RAW, 'schema_validation_failed', 'Long')
    expect(found?.summary).toBe("Long's answer was not in the expected format.")
    expect(found?.details).toContain('answer is not valid JSON')
    expect(found?.details).not.toContain('session_id')
  })
  it('puts any long or JSON error behind details', () => {
    expect(rawError('x'.repeat(201), null, 'Step')?.summary).toMatch(/failed/)
    expect(rawError('{"a": 1}', null, null)?.details).toBe('{"a": 1}')
    expect(rawError('Short and plain.', null, 'Step')).toBeNull()
  })
  it('keeps the raw text out of the run banner', () => {
    const detail = {
      ...RUN_LIVE_DETAIL,
      run: { ...RUN_LIVE, state: 'failed', error: RAW, error_code: 'schema_validation_failed' },
      steps: [
        {
          ...RUN_LIVE_DETAIL.steps[0],
          state: 'failed',
          decision: { error: RAW, error_code: 'schema_validation_failed' },
        },
      ],
    }
    const failure = runFailure(detail as never)
    expect(failure.reason).not.toContain('{')
    expect(failure.reason).toContain('expected format')
    expect(failure.details).toContain('answer is not valid JSON')
  })
})

describe('queued for a session', () => {
  const step = {
    ...RUN_LIVE_DETAIL.steps[0],
    state: 'running',
    decision: { detail: { cap_note: 'Waiting for a free agent session (the limit is 3)' } },
  }
  it('marks the step Queued', () => {
    expect(stepMark(step as never)).toEqual({ tone: 'running', label: 'Queued' })
  })
  it('reads Queued with one line in the run status', () => {
    render(
      <RunStatus
        run={{ ...RUN_LIVE, state: 'running' } as never}
        steps={[step] as never}
        onReadAsText={() => undefined}
      />,
    )
    expect(screen.getByText('Queued')).toBeInTheDocument()
    expect(screen.getByText(QUEUED_LINE)).toBeInTheDocument()
    expect(screen.queryByText('Running')).toBeNull()
  })
})

describe('a run that waits for someone with a long name', () => {
  it('keeps the whole status readable when the line is cut', () => {
    const sentence = 'Waiting for Bo Lindqvist (handed over from Dana Novak)'
    const step = {
      ...RUN_LIVE_DETAIL.steps[0],
      state: 'running',
      waits_for: {
        kind: 'question',
        who: 'person',
        name: 'Bo Lindqvist (handed over from Dana Novak)',
        you: false,
      },
    }
    render(
      <RunStatus
        run={{ ...RUN_LIVE, state: 'running' } as never}
        steps={[step] as never}
        onReadAsText={() => undefined}
      />,
    )
    expect(screen.getByText(sentence).closest('[title]')?.getAttribute('title')).toBe(sentence)
  })
})

describe('a step that waits for someone', () => {
  const waiting = (you: boolean, state = 'running') => ({
    ...RUN_LIVE_DETAIL.steps[0],
    state,
    waits_for: { kind: 'question', who: 'person', name: 'Bo Lindqvist', you },
  })

  it('needs the viewer only when it waits for them', () => {
    expect(stepMark(waiting(true) as never).tone).toBe('needs-you')
    expect(stepMark(waiting(true, 'waiting_for_approval') as never).tone).toBe('needs-you')
  })

  it('reads as waiting for that person when it waits for someone else', () => {
    expect(stepMark(waiting(false) as never)).toEqual({
      tone: 'waiting',
      label: 'Waiting for Bo Lindqvist',
    })
    expect(stepMark(waiting(false, 'waiting_for_approval') as never).tone).toBe('waiting')
  })
})

describe('the diagram of a run whose step waits for someone', () => {
  const model = diagramModel({
    goal: 'x',
    bindings: { checker: { person: 'dana@example.com' } },
    do: [{ ask: { human: '$bindings.checker', task: 'fine?' } }],
  } as never)
  const key = [...model.info.values()].find((meta) => meta.stepKey)?.stepKey ?? 'ask'
  const marks = (you: boolean) =>
    Object.values(
      overlayStatuses(
        model,
        [
          {
            id: 's1',
            run_id: 'r1',
            step_path: key,
            branch: '',
            state: 'running',
            decision: { waiting: 'human' },
            waits_for: { kind: 'question', who: 'person', name: 'Bo Lindqvist', you },
          } as never,
        ],
        false,
      ),
    )

  it('marks the step Needs you only for the person it waits for', () => {
    expect(marks(true).map((status) => status.tone)).toContain('needs-you')
    expect(marks(false).map((status) => status.tone)).not.toContain('needs-you')
    expect(marks(false)).toContainEqual({ tone: 'waiting', label: 'Waiting for Bo Lindqvist' })
  })
})

describe('the status line of a run that waits', () => {
  const line = (you: boolean) => {
    const step = {
      ...RUN_LIVE_DETAIL.steps[0],
      state: 'running',
      waits_for: { kind: 'question', who: 'person', name: 'Bo Lindqvist', you },
    }
    const { unmount } = render(
      <RunStatus
        run={{ ...RUN_LIVE, state: 'running' } as never}
        steps={[step] as never}
        onReadAsText={() => undefined}
      />,
    )
    const tone = screen
      .getByText(you ? 'Waiting for you' : 'Waiting for Bo Lindqvist')
      .closest('[data-tone]')
      ?.getAttribute('data-tone')
    unmount()
    return tone
  }

  it('needs the viewer only when the run waits for them', () => {
    expect(line(true)).toBe('needs-you')
    expect(line(false)).toBe('waiting')
  })
})

describe('the waiting mark', () => {
  it('draws the clock beside a status line that waits for someone else', () => {
    const step = {
      ...RUN_LIVE_DETAIL.steps[0],
      state: 'running',
      waits_for: { kind: 'question', who: 'person', name: 'Bo Lindqvist', you: false },
    }
    render(
      <RunStatus
        run={{ ...RUN_LIVE, state: 'running' } as never}
        steps={[step] as never}
        onReadAsText={() => undefined}
      />,
    )
    const mark = screen.getByText('Waiting for Bo Lindqvist').closest('[data-tone]')
    expect(mark?.querySelector('.status-mark__shape')).not.toBeNull()
  })

  it('draws the clock and keeps the whole word readable on the step card head', () => {
    render(
      <StepCardHead
        title="Review the large invoice"
        status={{
          tone: 'waiting',
          label: 'Waiting for Bo Lindqvist (handed over from Dana Novak)',
        }}
      />,
    )
    const word = screen.getByText('Waiting for Bo Lindqvist (handed over from Dana Novak)')
    expect(word.closest('[data-tone]')?.querySelector('.status-mark__shape')).not.toBeNull()
    expect(word.closest('[title]')?.getAttribute('title')).toBe(
      'Waiting for Bo Lindqvist (handed over from Dana Novak)',
    )
  })

  it('keeps the Handoffs state short, since the To column names who holds the question', () => {
    const step = {
      ...RUN_LIVE_DETAIL.steps[0],
      state: 'running',
      waits_for: { kind: 'question', who: 'person', name: 'Bo Lindqvist', you: false },
    }
    expect(handoffState(step as never)).toEqual({ tone: 'waiting', label: 'Waiting' })
  })
})

describe('a run that waits for you and for someone else', () => {
  it('says it waits for you, whichever step comes last', () => {
    const wait = (name: string, you: boolean) => ({
      waits_for: { kind: 'question', who: 'person', name, you },
    })
    const run = { ...RUN_LIVE, state: 'running' } as never
    expect(
      runSentence(run, [wait('Verify Admin', true), wait('Bo Lindqvist', false)] as never),
    ).toBe('Waiting for you')
    expect(runSentence(run, [wait('Bo Lindqvist', false)] as never)).toBe(
      'Waiting for Bo Lindqvist',
    )
  })
})

describe('a step whose rounds wait for you and for someone else', () => {
  const model = diagramModel({
    goal: 'x',
    bindings: { checker: { person: 'dana@example.com' } },
    do: [{ ask: { human: '$bindings.checker', task: 'fine?' } }],
  } as never)
  const key = [...model.info.values()].find((meta) => meta.stepKey)?.stepKey ?? 'ask'
  const round = (id: string, name: string, you: boolean) => ({
    id,
    run_id: 'r1',
    step_path: key,
    branch: '',
    state: 'running',
    decision: { waiting: 'human' },
    waits_for: { kind: 'question', who: 'person', name, you },
  })

  it('needs you whichever round comes first', () => {
    const mine = round('s1', 'Verify Admin', true)
    const theirs = round('s2', 'Bo Lindqvist', false)
    for (const steps of [
      [mine, theirs],
      [theirs, mine],
    ]) {
      const tones = Object.values(overlayFor(model, steps as never)).map((status) => status.tone)
      expect(tones).toContain('needs-you')
    }
  })
})
