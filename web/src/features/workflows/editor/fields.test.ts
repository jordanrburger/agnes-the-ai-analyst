import { describe, expect, it } from 'vitest'
import type { ContractView, EditorField } from '../types'
import { fieldControls, UNCHANGED } from './fields'

const APPROVAL: EditorField = {
  key: 'approval',
  label: 'Approval',
  help: 'Who approves before the action runs.',
  control: 'approval',
  required: false,
  binding_kinds: ['agent', 'person', 'role'],
}

const CONTRACT: ContractView = {
  name: 'slack.post_message',
  title: 'Post to Slack',
  effect: 'write',
  inputs: [],
  destinations: [],
}

const BODY = { call: 'slack.post_message', input: {} }

const CTX = {
  definition: {
    bindings: { checker: { agent: 'reviewer' }, boss: { person: 'boss@example.com' } },
    do: [{ post: BODY }],
  },
  contracts: new Map([[CONTRACT.name, CONTRACT]]),
  problems: () => [],
}

describe('approval control', () => {
  it('writes an agent approval only once its agent binding is picked', () => {
    const [control] = fieldControls(APPROVAL, BODY, CTX)
    const write = (values: Record<string, string>) =>
      control!.write!(
        { 'approval-mode': '', 'approval-agent': '', 'approval-person': '~owner', ...values },
        BODY,
      )
    expect(write({ 'approval-mode': 'agent' })).toBe(UNCHANGED)
    expect(write({ 'approval-mode': 'agent_person' })).toBe(UNCHANGED)
    expect(write({ 'approval-mode': 'agent', 'approval-agent': '$bindings.checker' })).toBe(
      'agent($bindings.checker)',
    )
    expect(write({ 'approval-mode': 'person' })).toBe('person')
    expect(write({ 'approval-mode': 'person', 'approval-person': '$bindings.boss' })).toBe(
      'person($bindings.boss)',
    )
  })
})

describe('an instance workflow’s app job', () => {
  const JOB_CONTRACT: ContractView = {
    name: 'app.run_job',
    title: 'Run a job of an app',
    effect: 'write',
    inputs: [
      { name: 'app', label: 'App', help: 'The app.', control: 'service_app', required: true },
      { name: 'job', label: 'Job', help: 'The job.', control: 'service_job', required: true },
    ],
    destinations: [],
  } as unknown as ContractView
  const INPUTS: EditorField = {
    key: 'input',
    label: 'Inputs',
    help: '',
    control: 'inputs',
    required: false,
  }
  const body = { call: 'app.run_job', input: { app: 'demo-sync', job: 'sync' }, approval: 'none' }
  const ctx = {
    ...CTX,
    contracts: new Map([[JOB_CONTRACT.name, JOB_CONTRACT]]),
    instance: true,
    appJobs: {
      apps: [{ slug: 'demo-sync', name: 'Demo sync', account: 'svc-sync' }],
      jobs: [
        { name: 'sync', words: 'manual', ownSchedule: false },
        { name: 'nightly', words: 'daily', ownSchedule: true },
      ],
      loading: false,
      grant: (app: string, job: string) => `grant ${app}/${job}`,
      appHelp: (help: string, app: string) => `${help} settings of ${app}`,
    },
  }

  it('picks the app and the job from lists, with no value to insert', () => {
    const fields = fieldControls(INPUTS, body, ctx).flatMap((control) => control.fields)
    const [app, job] = fields
    expect(app).toMatchObject({
      kind: 'select',
      options: [{ value: 'demo-sync', label: 'Demo sync', hint: 'as svc-sync' }],
    })
    expect(job).toMatchObject({ kind: 'select' })
    expect(job!.kind === 'select' && job!.options).toEqual([
      { value: 'sync', label: 'sync', hint: 'manual', unavailable: undefined },
      {
        value: 'nightly',
        label: 'nightly',
        hint: 'daily',
        unavailable: 'Runs on its own schedule; set it to manual first',
      },
    ])
    const appHelp = app!.help as (values: Record<string, string>) => unknown
    expect(appHelp({ [app!.name]: 'demo-sync' })).toMatch(/settings of demo-sync$/)
    const help = job!.help as (values: Record<string, string>) => unknown
    expect(help({ [job!.name]: 'sync' })).toEqual([
      expect.stringContaining('own schedule'),
      'grant demo-sync/sync',
    ])
  })

  it('draws one field per param of the picked job and writes them typed', () => {
    const withParams = {
      ...JOB_CONTRACT,
      inputs: [
        ...JOB_CONTRACT.inputs,
        { name: 'params', label: 'Params', help: '', control: 'job_params', required: false },
      ],
    } as unknown as ContractView
    const schema = {
      type: 'object',
      properties: {
        dry_run: { type: 'boolean', description: 'Report only.' },
        mode: { type: 'string', enum: ['full', 'delta'] },
        rows: { type: 'integer' },
      },
      required: ['mode'],
    }
    const source = { ...body, input: { ...body.input, params: { mode: 'delta', old: 1 } } }
    const controls = fieldControls(INPUTS, source, {
      ...ctx,
      contracts: new Map([[withParams.name, withParams]]),
      appJobs: { ...ctx.appJobs, jobs: [{ name: 'sync', ownSchedule: false, params: schema }] },
    })
    const params = controls.find((control) => control.key === 'input.params')!
    const [dryRun, mode, rows] = params.fields
    expect(dryRun).toMatchObject({ kind: 'select', label: 'Dry run' })
    expect(mode).toMatchObject({ kind: 'select', required: true })
    expect(rows).toMatchObject({ kind: 'custom', label: 'Rows' })
    const values = params.read(source)
    expect(values[mode!.name]).toBe('delta')
    expect(
      params.write!(
        { ...values, [dryRun!.name]: 'true', [rows!.name]: '5', [mode!.name]: 'full' },
        source,
      ),
    ).toEqual({ old: 1, dry_run: true, mode: 'full', rows: 5 })
    expect(params.write!({}, source)).toEqual({ mode: 'delta', old: 1 })
  })

  it('keeps untouched params as they were and a choice that looks like the empty one', () => {
    const withParams = {
      ...JOB_CONTRACT,
      inputs: [
        ...JOB_CONTRACT.inputs,
        { name: 'params', label: 'Params', help: '', control: 'job_params', required: false },
      ],
    } as unknown as ContractView
    const schema = {
      type: 'object',
      properties: {
        tables: { type: 'array', items: { type: 'string' } },
        mode: { type: 'string', enum: ['-', 'not set', 'full'] },
        dry_run: { type: 'boolean' },
        rows: { type: 'integer' },
      },
      required: [],
    }
    const source = {
      ...body,
      input: { ...body.input, params: { tables: [], mode: '-', dry_run: false } },
    }
    const [params] = fieldControls(INPUTS, source, {
      ...ctx,
      contracts: new Map([[withParams.name, withParams]]),
      appJobs: { ...ctx.appJobs, jobs: [{ name: 'sync', ownSchedule: false, params: schema }] },
    }).filter((control) => control.key === 'input.params')
    const [, , dryRun, rows] = params!.fields
    const values = params!.read(source)
    expect(
      params!.write!(
        { ...values, [dryRun!.name]: 'true', [rows!.name]: '9007199254740993' },
        source,
      ),
    ).toEqual({ tables: [], mode: '-', dry_run: true, rows: '9007199254740993' })
  })

  it('shows the approval fixed as Nobody, with the reason', () => {
    const [control] = fieldControls(APPROVAL, body, ctx)
    expect(control!.fields[0]).toMatchObject({
      kind: 'readonly',
      value: 'Nobody',
      help: 'An instance workflow starts its granted job without an approval.',
    })
  })
})

describe('a destination that takes several bindings', () => {
  const EMAIL: ContractView = {
    name: 'email.send',
    title: 'Send an email',
    effect: 'write',
    inputs: [
      {
        name: 'to',
        type: 'string_list',
        label: 'To',
        help: 'Who gets it.',
        control: 'binding',
        binding_kinds: ['email'],
        required: true,
      },
    ],
    destinations: [],
  } as unknown as ContractView
  const INPUTS: EditorField = {
    key: 'input',
    label: 'Inputs',
    help: '',
    control: 'inputs',
    required: false,
  }
  const definition = {
    bindings: { ops: { email: 'ops@example.com' }, sales: { email: 'sales@example.com' } },
  }
  const DUPLICATE = 'Ops is both in To and in Cc.'
  const ctx = {
    ...CTX,
    definition,
    contracts: new Map([[EMAIL.name, EMAIL]]),
    problems: (key: string) => (key === 'input.to' ? [DUPLICATE] : []),
  }

  it('picks bindings with toggles and writes a list, keeping values it does not offer', () => {
    const body = { call: 'email.send', input: { to: ['$bindings.ops', 'cfo@example.com'] } }
    const [control] = fieldControls(INPUTS, body, ctx)
    const [summary, ops, sales] = control!.fields
    expect(summary).toMatchObject({ kind: 'readonly', label: 'To' })
    expect(ops).toMatchObject({
      kind: 'toggle',
      label: 'Ops (ops@example.com)',
      problems: [DUPLICATE],
    })
    expect(sales).toMatchObject({
      kind: 'toggle',
      label: 'Sales (sales@example.com)',
      problems: [],
    })
    expect(control!.read(body)).toEqual({ [ops!.name]: true, [sales!.name]: false })
    expect(control!.write!({ [ops!.name]: true, [sales!.name]: true }, body)).toEqual([
      'cfo@example.com',
      '$bindings.ops',
      '$bindings.sales',
    ])
    expect(
      control!.write!(
        { [ops!.name]: false, [sales!.name]: false },
        { call: 'email.send', input: { to: ['$bindings.ops'] } },
      ),
    ).toBeNull()
    const value = summary!.kind === 'readonly' ? summary!.value : null
    expect(typeof value === 'function' && value({ [ops!.name]: true })).toBe(
      'cfo@example.com, Ops (ops@example.com)',
    )
  })
})

describe('a decision’s conditions', () => {
  const WHEN: EditorField = {
    key: 'switch.*.when',
    label: 'Condition',
    help: 'When this case runs.',
    control: 'condition',
    required: true,
  }

  it('keeps the condition field of a case whose condition was cleared, but not of the default', () => {
    const body = { switch: [{ when: '$a.ok', do: [] }, { do: [] }, { default: [] }] }
    const keys = fieldControls(WHEN, body, CTX).map((control) => control.key)
    expect(keys).toEqual(['switch.0.when', 'switch.1.when'])
  })
})
