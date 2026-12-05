import { describe, expect, it } from 'vitest'
import type { ContractView, Definition, EditorCatalogue, EditorField } from '../types'
import { bindingOptions, fieldControls, stepControls, UNCHANGED } from './fields'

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

describe('person step control', () => {
  const PERSON_KINDS = ['person', 'role']
  const HUMAN: EditorField = {
    key: 'human',
    label: 'Person',
    help: 'Who answers.',
    control: 'binding',
    required: true,
    binding_kinds: PERSON_KINDS,
  }
  const FALLBACK: EditorField = {
    key: 'fallback',
    label: 'If nobody started the run',
    help: 'Who answers a run nobody started.',
    control: 'binding',
    required: false,
    binding_kinds: PERSON_KINDS,
  }
  const catalogue = {
    kinds: {
      human: { label: 'Person step', fields: [HUMAN, FALLBACK], structure: [], yaml_only: [] },
    },
  } as unknown as EditorCatalogue

  it('asks whoever started the run and writes the fallback only beside that choice', () => {
    const body = { human: '$run.starter', task: 'Fox or Jetta?' }
    const controls = stepControls(catalogue, 'human', body, CTX)
    expect(controls.map((control) => control.key)).toEqual(['human'])
    const [control] = controls
    expect(control!.fields.map((field) => field.label)).toEqual([
      'Person',
      'If nobody started the run',
    ])
    expect(control!.read(body)).toEqual({ human: '$run.starter', fallback: '~owner' })
    const shown = control!.fields[1]!.visibleWhen!
    expect(shown({ human: '$run.starter' })).toBe(true)
    expect(shown({ human: '$bindings.boss' })).toBe(false)
    const starter = { human: '$run.starter', fallback: '$bindings.boss' }
    expect(control!.write!(starter, body)).toBe('$run.starter')
    expect(control!.also!(starter, body)).toEqual([{ key: 'fallback', value: '$bindings.boss' }])
    expect(control!.also!({ human: '$run.starter', fallback: '~owner' }, body)).toEqual([])
    const withFallback = { ...body, fallback: '$bindings.boss' }
    expect(
      control!.also!({ human: '$bindings.boss', fallback: '$bindings.boss' }, withFallback),
    ).toEqual([{ key: 'fallback', value: null }])
  })

  it('drops the answer fields when a question becomes a message', () => {
    const ANSWER: EditorField = {
      key: 'answer',
      label: 'Answer',
      help: 'Whether the run waits for the person.',
      control: 'select',
      required: false,
      options: [
        { value: 'required', label: 'The person answers' },
        { value: 'none', label: 'No answer, only a message' },
      ],
    }
    const withAnswer = {
      kinds: {
        human: { label: 'Person step', fields: [HUMAN, ANSWER], structure: [], yaml_only: [] },
      },
    } as unknown as EditorCatalogue
    const question = {
      human: '$bindings.boss',
      task: 'Fine?',
      output_schema: { ok: 'bool' },
      escalate: { after_hours: 24, to: 'manager' },
    }
    const answer = stepControls(withAnswer, 'human', question, CTX).find(
      (control) => control.key === 'answer',
    )
    expect(answer!.also!({ answer: 'none' }, question)).toEqual([
      { key: 'output_schema', value: null },
      { key: 'escalate', value: null },
    ])
    expect(answer!.also!({ answer: 'required' }, question)).toEqual([])
    expect(answer!.read(question)).toEqual({ answer: 'required' })
    expect(answer!.read({ ...question, answer: 'none' })).toEqual({ answer: 'none' })
    expect(answer!.write!({ answer: 'required' }, question)).toBeNull()
    expect(answer!.write!({ answer: 'none' }, question)).toBe('none')
  })

  it('sets an escalation as one whole value and removes it with the hours', () => {
    const escalation = (
      key: string,
      control: EditorField['control'],
      extra: Partial<EditorField>,
    ) => ({ key, label: key, help: '', control, required: false, ...extra }) as EditorField
    const fields = [
      HUMAN,
      escalation('escalate.after_hours', 'number', { limits: { minimum: 1, maximum: 720 } }),
      escalation('escalate.to', 'binding', {
        binding_kinds: PERSON_KINDS,
        options: [{ value: 'manager', label: 'manager' }],
      }),
      escalation('escalate.mode', 'select', {
        options: [
          { value: 'add', label: 'add' },
          { value: 'hand_over', label: 'hand_over' },
        ],
      }),
    ]
    const withEscalation = {
      kinds: { human: { label: 'Person step', fields, structure: [], yaml_only: [] } },
    } as unknown as EditorCatalogue
    const plain = { human: '$bindings.boss', task: 'Fine?' }
    const keys = (body: Record<string, unknown>) =>
      stepControls(withEscalation, 'human', body, CTX).map((control) => control.key)
    expect(keys(plain)).toEqual(['human', 'escalate'])
    expect(keys({ ...plain, answer: 'none' })).toEqual(['human'])
    const control = stepControls(withEscalation, 'human', plain, CTX)[1]!
    const empty = control.read(plain)
    expect(empty).toEqual({
      'escalate-after_hours': null,
      'escalate-to': 'manager',
      'escalate-mode': 'add',
    })
    expect(control.fields.slice(1).map((field) => field.visibleWhen!(empty))).toEqual([
      false,
      false,
    ])
    const filled = { ...empty, 'escalate-after_hours': 24 }
    expect(control.fields.slice(1).map((field) => field.visibleWhen!(filled))).toEqual([true, true])
    expect(control.write!(filled, plain)).toEqual({ after_hours: 24, to: 'manager' })
    expect(
      control.write!(
        { ...filled, 'escalate-to': '$bindings.boss', 'escalate-mode': 'hand_over' },
        plain,
      ),
    ).toEqual({ after_hours: 24, to: '$bindings.boss', mode: 'hand_over' })
    const saved = { ...plain, escalate: { after_hours: 48, to: '$bindings.boss', mode: 'add' } }
    expect(control.read(saved)).toEqual({
      'escalate-after_hours': 48,
      'escalate-to': '$bindings.boss',
      'escalate-mode': 'add',
    })
    expect(control.write!({ ...control.read(saved), 'escalate-after_hours': 12 }, saved)).toEqual({
      after_hours: 12,
      to: '$bindings.boss',
      mode: 'add',
    })
    expect(
      control.write!({ ...control.read(saved), 'escalate-after_hours': null }, saved),
    ).toBeNull()
  })
})

describe('a service workflow’s app job', () => {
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
      help: 'A service workflow starts its granted job without an approval.',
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

  it('writes the recipients back, keeping the values it does not offer, and shows their problems', () => {
    const body = { call: 'email.send', input: { to: ['$bindings.ops', 'cfo@example.com'] } }
    const [control] = fieldControls(INPUTS, body, ctx)
    expect(control!.fields.flatMap((field) => field.problems ?? [])).toContain(DUPLICATE)
    expect(control!.write!(control!.read(body), body)).toEqual(['cfo@example.com', '$bindings.ops'])
    expect(control!.write!({}, { call: 'email.send', input: { to: ['$bindings.ops'] } })).toBeNull()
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

describe('the tools of a connection', () => {
  const SCHEMA = {
    type: 'object',
    properties: {
      query: { type: 'string', description: 'What to look for.' },
      limit: { type: 'integer' },
    },
    required: ['query'],
  }
  const READ = {
    name: 'tool.read',
    title: 'Read with a tool of a connection',
    effect: 'read',
    inputs: [
      { name: 'connection', label: 'Connection', help: '', control: 'binding', required: true },
      { name: 'tool', label: 'Tool', help: 'The tool.', control: 'text_with_refs', required: true },
      { name: 'arguments', label: 'Arguments', help: '', type: 'object', required: false },
    ],
    destinations: [],
  } as unknown as ContractView
  const WRITE = { ...READ, name: 'tool.write', title: 'Change with a tool', effect: 'write' }
  const choices = new Map([
    [
      'crm',
      {
        binding: 'crm',
        connection: 'crm-source',
        state: 'ready' as const,
        personalLogin: true,
        tools: [
          {
            name: 'search',
            description: 'Finds accounts.',
            schema: SCHEMA,
            readOnly: true,
            mayCall: true,
          },
          {
            name: 'create_ticket',
            description: 'Opens one.',
            schema: {},
            readOnly: false,
            mayCall: true,
          },
        ],
      },
    ],
  ])
  const ctx = {
    definition: { bindings: { crm: { connection: 'crm-source' } }, do: [] },
    contracts: new Map([
      [READ.name, READ],
      [WRITE.name, WRITE],
    ]),
    problems: () => [],
    connectionTools: choices,
  }
  const CALL: EditorField = {
    key: 'call',
    label: 'Action',
    help: 'What it does.',
    control: 'select',
    required: true,
    options: [{ value: 'tool.read', label: 'Read with a tool', group: 'Connections' }],
  }
  const INPUTS: EditorField = {
    key: 'input',
    label: 'Inputs',
    help: '',
    control: 'inputs',
    required: false,
  }
  const read = {
    call: 'tool.read',
    input: { connection: '$bindings.crm', tool: 'search', arguments: { query: 'acme', extra: 1 } },
  }

  it('lists the tools of each connection binding in the action select and writes the step for a pick', () => {
    const [control] = fieldControls(CALL, {}, ctx)
    const select = control!.fields[0]!
    expect(select.kind === 'select' && select.options.map((option) => option.group)).toEqual([
      'Connections',
      'Tools of Crm',
      'Tools of Crm',
    ])
    const values = { call: 'connection-tool:crm:create_ticket' }
    expect(control!.write!(values, { call: 'tool.read' })).toBe('tool.write')
    expect(control!.also!(values, read)).toEqual([
      { key: 'input.connection', value: '$bindings.crm' },
      { key: 'input.tool', value: 'create_ticket' },
      { key: 'input.arguments', value: null },
    ])
    expect(control!.write!({ call: 'connection-tool:crm:search' }, read)).toBe('tool.read')
    expect(control!.read(read)).toEqual({ call: 'connection-tool:crm:search' })
  })

  it('picks the tool from the connection and switches between reading and changing', () => {
    const [, tool] = fieldControls(INPUTS, read, ctx).flatMap((control) => control)
    const select = tool!.fields[0]!
    expect(select.kind === 'select' && select.options.map((option) => option.value)).toEqual([
      'search',
      'create_ticket',
    ])
    const values = { 'input-tool': 'create_ticket' }
    expect(tool!.write!(values, read)).toBe('create_ticket')
    expect(tool!.also!(values, read)).toEqual([
      { key: 'call', value: 'tool.write' },
      { key: 'input.arguments', value: null },
    ])
  })

  it('falls back to a text field that names the reason when the connection’s tools cannot be listed', () => {
    const lost = new Map([['crm', { ...choices.get('crm')!, state: 'hidden' as const }]])
    const [, tool] = fieldControls(INPUTS, read, { ...ctx, connectionTools: lost }).flatMap(
      (control) => control,
    )
    expect(tool!.fields[0]).toMatchObject({ kind: 'custom' })
    expect(JSON.stringify(tool!.fields[0]!.help)).toMatch(/connection you can’t see/)
  })

  it('draws the arguments from the tool’s schema and keeps what it cannot draw', () => {
    const [, , args] = fieldControls(INPUTS, read, ctx).flatMap((control) => control)
    const names = args!.fields.map((field) => field.name)
    expect(names).toEqual([
      'input-arguments-query',
      'input-arguments-limit',
      'ro-input-arguments-others',
    ])
    expect(args!.fields[2]).toMatchObject({ kind: 'readonly', help: 'Changed in the YAML only.' })
    expect(args!.read(read)).toEqual({
      'input-arguments-query': 'acme',
      'input-arguments-limit': '',
    })
    expect(
      args!.write!(
        { 'input-arguments-query': '$lookup.output.text', 'input-arguments-limit': '5' },
        read,
      ),
    ).toEqual({ query: '$lookup.output.text', limit: 5, extra: 1 })
  })

  it('offers an agent each read-only tool of a connection that signs in as each person', () => {
    const TOOLS: EditorField = {
      key: 'tools',
      label: 'What the agent may use',
      help: '',
      control: 'select',
      required: false,
      options: [],
    }
    const body = { agent: '$bindings.a', tools: ['$bindings.crm.search', '$bindings.old.gone'] }
    const [control] = fieldControls(TOOLS, body, ctx)
    const toggles = control!.fields.filter((field) => field.kind === 'toggle')
    expect(toggles.map((field) => field.label)).toEqual(['search of Crm'])
    expect(control!.fields.at(-1)).toMatchObject({ kind: 'readonly', value: 'gone of Old' })
    expect(control!.read(body)).toEqual({ 'tools-connection--bindings-crm-search': true })
    expect(control!.write!({ 'tools-connection--bindings-crm-search': false }, body)).toEqual([
      '$bindings.old.gone',
    ])
    const shared = new Map([['crm', { ...choices.get('crm')!, personalLogin: false }]])
    const [none] = fieldControls(TOOLS, body, { ...ctx, connectionTools: shared })
    expect(none!.fields.some((field) => field.kind === 'toggle')).toBe(false)
  })
})

describe('an agent binding in Step settings', () => {
  it('is named by the agent first, as the card header names it', () => {
    const definition = {
      bindings: { assistant: { agent: 'default' } },
    } as unknown as Definition
    expect(bindingOptions(definition, ['agent'])[0]?.label).toBe('Default (assistant)')
  })
})
