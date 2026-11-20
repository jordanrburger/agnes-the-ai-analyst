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
    const help = job!.help as (values: Record<string, string>) => unknown
    expect(help({ [job!.name]: 'sync' })).toEqual([
      expect.stringContaining('own schedule'),
      'grant demo-sync/sync',
    ])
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
