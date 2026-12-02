import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { diagramModel } from './diagram'
import { laneGraph } from './laneGraph'
import { MetaLine, metaParts } from './pageMeta'
import { overlayStatuses } from './RunOverlay'
import { runLanes } from './runLanes'
import { plainRunError } from './runs'
import { firstMissing, missingText, buildAnswer } from './taskAnswer'
import type { Definition, RunStep, WorkflowShow } from './types'

let clock = 0
const step = (step_path: string, extra: Partial<RunStep> = {}): RunStep => {
  clock += 1
  const at = new Date(Date.UTC(2026, 11, 1, 9, 0, clock)).toISOString()
  return {
    id: `r8s${clock}`,
    run_id: 'r',
    step_path,
    branch: '',
    iteration: 0,
    state: 'succeeded',
    attempts: 1,
    max_attempts: 1,
    decision: null,
    output: null,
    started_at: at,
    finished_at: at,
    ...extra,
  }
}

const SHOW = {
  artifact_id: 'a',
  owner_user_id: 'owner',
  owner_name: 'Dana Novak',
  owner_email: 'dana@example.com',
  versions: [{ version_number: 8 }],
  active_version: 7,
  version: {
    version_number: 8,
    definition: { workflow: 'w', trigger: { schedule: '0 7 * * 1' }, do: [] },
  },
} as unknown as WorkflowShow

describe('the header subtitle', () => {
  it('says the version fact as its own sentence', () => {
    const parts = metaParts({
      show: SHOW,
      viewer: { id: 'owner', email: null, isAdmin: false },
      state: { kind: 'active', tone: 'ready', label: 'Active' },
      schedule: null,
    })
    const text = renderToStaticMarkup(<MetaLine parts={parts} />)
    expect(text).toMatch(/\. Version 8 is saved, not active\.$/)
    expect(text).not.toMatch(/ and version/i)
  })

  it('names who can activate a never-run draft owned by someone else', () => {
    const draft = { ...SHOW, active_version: null } as WorkflowShow
    const parts = metaParts({
      show: draft,
      viewer: { id: 'admin', email: null, isAdmin: true },
      state: { kind: 'draft', tone: 'draft', label: 'Draft' },
      schedule: null,
    })
    expect(renderToStaticMarkup(<MetaLine parts={parts} />)).toContain(
      'Only Dana Novak can activate it.',
    )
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

const FORK: Definition = {
  workflow: 'w',
  trigger: { schedule: '0 7 * * 1' },
  do: [
    {
      checks: {
        fork: {
          one: { call: 'agnes.query', input: { sql: 'select 1' } },
          two: { call: 'agnes.query', input: { sql: 'select 2' } },
        },
      },
    },
    { after: { agent: 'writer' } },
  ],
}

describe('a parallel group in lane modes', () => {
  it('is not drawn as a step of its own', () => {
    const model = diagramModel(FORK)
    const flat = laneGraph(model.nodes, model.edges)
    expect(flat.nodes.some((node) => node.id === 'n:checks')).toBe(false)
    expect(flat.nodes.some((node) => node.id === 'n:one')).toBe(true)
    expect(flat.nodes.some((node) => node.id === 'n:two')).toBe(true)
  })
})

describe('lanes stay put between runs of one version', () => {
  const model = diagramModel(FORK)
  const order = (starter: string | null) =>
    runLanes({
      mode: 'who',
      model,
      definition: FORK,
      starter,
      viewer: { name: 'Dana', email: 'dana@example.com' },
    }).lanes.map((lane) => lane.id)

  it('does not move the start into the starter lane', () => {
    expect(order('Dana')).toEqual(order(null))
  })
})

describe('a decision whose branch waits', () => {
  const DEFINITION: Definition = {
    workflow: 'w',
    trigger: { manual: true },
    do: [
      {
        route: {
          switch: [
            { when: true, do: [{ ask: { human: 'dana@example.com', task: 'OK?' } }] },
            { default: [{ log: { agent: 'reviewer' } }] },
          ],
        },
      },
    ],
  }

  it('reads Done once it took an outcome', () => {
    const model = diagramModel(DEFINITION)
    const statuses = overlayStatuses(
      model,
      [step('route', { state: 'running', decision: { case: 0 } })],
      false,
    )
    const id = [...model.info.entries()].find(([, meta]) => meta.stepKey === 'route')?.[0]
    expect(id).toBeDefined()
    expect(statuses[id as string]?.tone).toBe('ready')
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
