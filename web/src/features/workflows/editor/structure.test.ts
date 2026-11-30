import { describe, expect, it, vi } from 'vitest'
import type { OverflowMenuItem } from '../../../patterns'
import { diagramModel } from '../diagram'
import type { ContractView, EditOp, EditorCatalogue } from '../types'
import type { Control } from './fields'
import { stepTitles } from './ops'
import {
  dropSlots,
  freshBranchName,
  kindMenu,
  moveTargets,
  placesOf,
  shownControls,
  stepMenu,
  structurePending,
  undoLast,
} from './structure'

const CATALOGUE: EditorCatalogue = {
  workflow: { fields: [], structure: [], yaml_only: [] },
  kinds: {},
  insertable: [
    { kind: 'agent', label: 'Agent', category: 'An agent', icon: 'agent', description: 'A' },
    { kind: 'human', label: 'Person step', category: 'A person', icon: 'person', description: 'P' },
    { kind: 'call', label: 'Action', category: 'A system', icon: 'action', description: 'C' },
    { kind: 'switch', label: 'Decision', category: 'Flow', icon: 'decision', description: 'D' },
    { kind: 'fork', label: 'At the same time', category: 'Flow', icon: 'fork', description: 'F' },
    { kind: 'for', label: 'Repeat', category: 'Flow', icon: 'repeat', description: 'R' },
    { kind: 'rework', label: 'Rework block', category: 'Flow', icon: 'rework', description: 'W' },
  ],
  action_groups: [
    { label: 'Agnes data', icon: 'data', description: 'Query tables', actions: ['agnes.query'] },
    { label: 'Email', icon: 'email', description: 'Send an email', actions: ['email.send'] },
    {
      label: 'Slack',
      icon: 'slack',
      description: 'Post a message',
      actions: ['slack.post_message'],
    },
    {
      label: 'Linear',
      icon: 'linear',
      description: 'Read issues',
      actions: ['linear.read_issues'],
    },
    { label: 'Apps', icon: 'app', description: 'Run a job of an app', actions: ['app.run_job'] },
  ],
  unavailable_actions: [
    {
      name: 'app.run_job',
      label: 'Run a job of an app',
      service: 'Apps',
      service_icon: 'app',
      description: 'Starts one job.',
      reason: 'Only a service workflow runs a job of an app.',
    },
  ],
}

function contract(
  name: string,
  provider: string,
  effect: string,
  extra: Partial<ContractView> = {},
): ContractView {
  return {
    name,
    title: name,
    provider,
    effect,
    via: 'call',
    inputs: [],
    destinations: [],
    ...extra,
  }
}

const CONTRACTS: ContractView[] = [
  contract('slack.post_message', 'slack', 'write', {
    title: 'Post a Slack message',
    service: 'Slack',
    description: 'Posts a message.',
  }),
  contract('linear.read_issues', 'linear', 'read', {
    title: 'Read Linear issues',
    service: 'Linear',
    description: 'Lists issues.',
  }),
  contract('agnes.query', 'agnes', 'read', {
    title: 'Run a fixed query',
    service: 'Agnes data',
    description: 'Runs one query.',
  }),
  contract('email.send', 'agnes', 'write', {
    title: 'Send an email in a person’s name',
    service: 'Email',
    description: 'Sends an email.',
    requires_person_approval: true,
  }),
  contract('agent.start', 'agnes', 'write', { title: 'Start an agent run', via: 'agent_step' }),
  contract('app.run_job', 'agnes', 'write', {
    title: 'Run a job of an app',
    service: 'Apps',
    description: 'Starts one job.',
  }),
]

const DEFINITION = {
  workflow: 'triage',
  do: [
    { draft: { title: 'Draft summary', agent: '$bindings.writer', task: 'Draft it' } },
    {
      decide: {
        switch: [
          { when: '$draft.output.ok', do: [{ notify: { call: 'slack.post_message' } }] },
          { default: 'end' },
        ],
      },
    },
    {
      both: {
        fork: {
          left: { agent: '$bindings.writer', task: 'Left' },
          right: { do: [{ inner: { agent: '$bindings.writer', task: 'Inner' } }] },
        },
      },
    },
    { ask: { human: '$bindings.boss', task: 'Check it' } },
  ],
}

const labels = (menu: readonly OverflowMenuItem[]) => menu.map((item) => item.label)

describe('the kind menu behind a +', () => {
  it('offers every kind under its category, with the actions grouped by service', () => {
    const onPick = vi.fn()
    const menu = kindMenu({
      catalogue: CATALOGUE,
      loading: false,
      contracts: CONTRACTS,
      instance: false,
      root: true,
      onPick,
    })
    expect(labels(menu)).toEqual([
      'Agent',
      'Person step',
      'Action',
      'Decision',
      'At the same time',
      'Repeat',
      'Rework block',
    ])
    expect(menu.map((item) => item.heading)).toEqual([
      'An agent',
      'A person',
      'A system',
      'Flow',
      undefined,
      undefined,
      undefined,
    ])
    expect(menu[0]).toMatchObject({ description: 'A' })
    expect(menu.every((item) => item.icon)).toBe(true)
    expect(menu[2]).toMatchObject({ find: 'Find an action' })
    const groups = menu[2]!.items ?? []
    expect(labels(groups)).toEqual(['Agnes data', 'Email', 'Slack', 'Linear', 'Apps'])
    expect(groups.map((item) => item.description)).toEqual([
      'Query tables',
      'Send an email',
      'Post a message',
      'Read issues',
      'Run a job of an app',
    ])
    expect(groups.slice(0, 4).every((item) => !item.disabled && item.icon)).toBe(true)
    expect(groups[4]).toMatchObject({
      disabled: true,
      disabledReason: 'Only a service workflow runs a job of an app.',
    })
    expect(labels(groups[4]!.items ?? [])).toEqual(['Run a job of an app'])
    const [email, slack, linear] = [groups[1]!, groups[2]!, groups[3]!].map(
      (group) => group.items?.[0],
    )
    expect(email!.description).toBe('Sends an email. A person approves it before it runs.')
    expect(linear!.description).toBe('Lists issues.')
    expect(slack!.description).toBe('Posts a message. Needs an approval before it runs.')
    slack!.onSelect?.()
    expect(onPick).toHaveBeenLastCalledWith('call', CONTRACTS[0])
    menu[3]!.onSelect?.()
    expect(onPick).toHaveBeenLastCalledWith('switch')
  })

  it('adds one group per connection binding with its tools, which insert a tool step', () => {
    const onPick = vi.fn()
    const tool = {
      name: 'search',
      description: 'Finds.',
      schema: {},
      readOnly: true,
      mayCall: true,
    }
    const menu = kindMenu({
      catalogue: CATALOGUE,
      loading: false,
      contracts: CONTRACTS,
      instance: false,
      root: true,
      connectionTools: new Map([
        [
          'crm',
          { binding: 'crm', connection: 'c', state: 'ready', personalLogin: true, tools: [tool] },
        ],
      ]),
      onPick,
    })
    const groups = menu[2]!.items ?? []
    expect(labels(groups).at(-2)).toBe('Tools of Crm')
    const leaf = groups.at(-2)!.items![0]!
    expect(leaf.label).toBe('search')
    leaf.onSelect?.()
    expect(onPick).toHaveBeenLastCalledWith('call', undefined, { binding: 'crm', tool })
  })

  it('marks only a tool that changes something, cuts its text to a sentence and keeps a loading or hidden connection as a disabled group', () => {
    const tools = [
      {
        name: 'search',
        description: 'Finds. More words.',
        schema: {},
        readOnly: true,
        mayCall: true,
      },
      { name: 'create', description: 'Opens one.', schema: {}, readOnly: false, mayCall: true },
      { name: 'drop', description: '', schema: {}, readOnly: false, mayCall: false },
    ]
    const menu = kindMenu({
      catalogue: CATALOGUE,
      loading: false,
      contracts: CONTRACTS,
      instance: false,
      root: true,
      connectionTools: new Map([
        ['crm', { binding: 'crm', connection: 'c', state: 'ready', personalLogin: true, tools }],
        [
          'hr',
          { binding: 'hr', connection: 'h', state: 'loading', personalLogin: false, tools: [] },
        ],
        [
          'ops',
          { binding: 'ops', connection: 'o', state: 'hidden', personalLogin: false, tools: [] },
        ],
      ]),
      onPick: vi.fn(),
    })
    const groups = menu[2]!.items ?? []
    const crm = groups.find((group) => group.label === 'Tools of Crm')!
    expect(crm.items!.map((item) => item.description)).toEqual([
      'Finds.',
      'Opens one. Needs an approval before it runs.',
      'Needs an approval before it runs.',
    ])
    expect(crm.items![2]).toMatchObject({ disabled: true })
    const hr = groups.find((group) => group.label === 'Tools of Hr')!
    const ops = groups.find((group) => group.label === 'Tools of Ops')!
    expect(hr).toMatchObject({ disabled: true, disabledReason: 'Loading the tools…' })
    expect(ops.disabledReason).toMatch(/connection you can’t see/)
  })

  it('offers a service workflow only its job, and only in its own list', () => {
    const onPick = vi.fn()
    const ready = { ...CATALOGUE, unavailable_actions: [] }
    const base = { catalogue: ready, loading: false, contracts: CONTRACTS, onPick }
    const menu = kindMenu({ ...base, instance: true, root: true })
    expect(labels(menu)).toEqual(['Run a job of an app'])
    expect(menu[0]).toMatchObject({ description: 'Starts one job.' })
    menu[0]!.onSelect?.()
    expect(onPick).toHaveBeenCalledWith('call', CONTRACTS[5])
    expect(kindMenu({ ...base, catalogue: CATALOGUE, instance: true, root: true })).toEqual([
      expect.objectContaining({ label: 'Run a job of an app', disabled: true }),
    ])
    expect(kindMenu({ ...base, instance: true, root: false })).toEqual([
      expect.objectContaining({
        disabled: true,
        disabledReason: 'A service workflow keeps all its steps in one list.',
      }),
    ])
    expect(kindMenu({ ...base, contracts: [], instance: true, root: true })[0]).toMatchObject({
      disabled: true,
      disabledReason: expect.stringContaining('offers no job'),
    })
    expect(
      kindMenu({ ...base, catalogue: undefined, loading: true, instance: false, root: true }),
    ).toEqual([
      { label: 'Add a step', disabled: true, disabledReason: 'Loading the kinds of step…' },
    ])
  })
})

describe('the ⋯ menu of a step', () => {
  const titles = stepTitles(DEFINITION)
  const places = placesOf(DEFINITION)
  const actions = () => ({ move: vi.fn(), moveTo: vi.fn(), remove: vi.fn() })

  it('moves a step within its list and says why at the ends', () => {
    const first = actions()
    const menu = stepMenu('draft', places.get('draft'), titles, first)
    expect(labels(menu)).toEqual(['Move earlier', 'Move later', 'Move to…', 'Delete'])
    expect(menu[0]).toMatchObject({
      disabled: true,
      disabledReason: '“Draft summary” is already the first step here.',
    })
    menu[1]!.onSelect?.()
    expect(first.move).toHaveBeenCalledWith({ list: { owner: null, part: 'do' }, after: 'decide' })
    menu[3]!.onSelect?.()
    expect(first.remove).toHaveBeenCalled()

    const middle = actions()
    const both = stepMenu('both', places.get('both'), titles, middle)
    both[0]!.onSelect?.()
    expect(middle.move).toHaveBeenCalledWith({ list: { owner: null, part: 'do' }, after: 'draft' })
    const decide = actions()
    stepMenu('decide', places.get('decide'), titles, decide)[0]!.onSelect?.()
    expect(decide.move).toHaveBeenCalledWith({ list: { owner: null, part: 'do' }, after: null })

    expect(stepMenu('ask', places.get('ask'), titles, actions())[1]).toMatchObject({
      disabled: true,
      disabledReason: '“Ask” is already the last step here.',
    })
    const alone = stepMenu('notify', places.get('notify'), titles, actions())
    expect(alone.slice(0, 2).every((item) => item.disabled === true)).toBe(true)
  })

  it('gives a branch no order and keeps a fork at two branches', () => {
    const menu = stepMenu('left', places.get('left'), titles, actions())
    expect(menu[0]).toMatchObject({
      disabled: true,
      disabledReason: 'Branches run at the same time, so they have no order.',
    })
    expect(menu[3]).toMatchObject({
      label: 'Delete',
      disabled: true,
      disabledReason: '“Both” needs at least 2 branches; add another one first.',
    })
    expect(stepMenu('gone', places.get('gone'), titles, actions())).toEqual([])
  })
})

describe('the places a step can move to', () => {
  it('lists the slots in reading order without its own place or the inside of itself', () => {
    const model = diagramModel(DEFINITION, { edit: true })
    const titles = stepTitles(DEFINITION)
    const draft = moveTargets(model.slots, DEFINITION, 'draft', titles)
    expect(draft.map((target) => `${target.group} | ${target.label}`)).toEqual([
      'In “Decide”, case 1 | At the start',
      'In “Decide”, case 1 | After “Notify”',
      'In the workflow | After “Decide”',
      'In “Right” | At the start',
      'In “Right” | After “Inner”',
      'In the workflow | After “Both”',
      'In the workflow | After “Ask”',
    ])
    expect(draft[2]!.slot).toEqual({ list: { owner: null, part: 'do' }, after: 'decide' })
    const both = moveTargets(model.slots, DEFINITION, 'both', titles)
    expect(both.some((target) => target.group === 'In “Right”')).toBe(false)
    expect(both.some((target) => target.label === 'After “Decide”')).toBe(false)
    expect(both.some((target) => target.label === 'After “Both”')).toBe(false)
  })

  it('offers a drag the places Move to… offers, and none for a branch its fork cannot lose', () => {
    const model = diagramModel(DEFINITION, { edit: true })
    const places = placesOf(DEFINITION)
    const titles = stepTitles(DEFINITION)
    expect(dropSlots(model.slots, DEFINITION, 'draft', places.get('draft'))).toEqual(
      moveTargets(model.slots, DEFINITION, 'draft', titles).map((target) => target.id),
    )
    expect(dropSlots(model.slots, DEFINITION, 'left', places.get('left'))).toEqual([])
    expect(dropSlots(model.slots, DEFINITION, 'gone', places.get('gone'))).toEqual([])
  })
})

describe('structure helpers', () => {
  it('shows one of a loop’s list or condition, names a new branch and waits for a structural preview', () => {
    const control = (key: string): Control => ({ key, fields: [], read: () => ({}) })
    const controls = ['title', 'for.in', 'for.while', 'for.max_iterations'].map(control)
    const keys = (body: Record<string, unknown>) =>
      shownControls(body, controls).map((entry) => entry.key)
    expect(keys({ for: { in: '$list.output.items', do: [] } })).toEqual([
      'title',
      'for.in',
      'for.max_iterations',
    ])
    expect(keys({ for: { while: 'true', do: [] } })).toEqual([
      'title',
      'for.while',
      'for.max_iterations',
    ])
    expect(keys({ agent: '$bindings.writer' })).toHaveLength(4)

    expect(freshBranchName(DEFINITION, 3)).toBe('branch_3')
    expect(
      freshBranchName({ do: [{ branch_3: { agent: 'x' } }], bindings: { branch_4: {} } }, 3),
    ).toBe('branch_5')

    const insert: EditOp = { op: 'add_case', step: 'decide' }
    const title: EditOp = { op: 'set', step: 'draft', field: 'title', value: 'Draft' }
    const answered = { ops: [{ index: 0, applied: true }] }
    expect(structurePending({ ops: [title, insert], preview: answered, checking: true })).toBe(true)
    expect(structurePending({ ops: [insert, title], preview: answered, checking: true })).toBe(
      false,
    )
    expect(structurePending({ ops: [title, insert], preview: answered, checking: false })).toBe(
      false,
    )
  })

  it('undoes an action only while it is still the last change', () => {
    const remove: EditOp = { op: 'delete', step: 'draft' }
    const later: EditOp = { op: 'set', step: 'ask', field: 'title', value: 'Ask' }
    const undo = vi.fn()
    expect(undoLast({ ops: [later, remove], undo }, [remove])).toBe(true)
    expect(undo).toHaveBeenCalledTimes(1)
    expect(undoLast({ ops: [remove, later], undo }, [remove])).toBe(false)
    expect(undo).toHaveBeenCalledTimes(1)
  })
})
