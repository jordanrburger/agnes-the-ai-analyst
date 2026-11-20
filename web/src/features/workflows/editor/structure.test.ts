import { describe, expect, it, vi } from 'vitest'
import type { OverflowMenuItem } from '../../../patterns'
import { diagramModel } from '../diagram'
import type { ContractView, EditOp, EditorCatalogue } from '../types'
import type { Control } from './fields'
import { stepTitles } from './ops'
import {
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
    { kind: 'agent', label: 'Agent' },
    { kind: 'human', label: 'Person step' },
    { kind: 'call', label: 'Action' },
    { kind: 'switch', label: 'Decision' },
    { kind: 'fork', label: 'At the same time' },
    { kind: 'for', label: 'Repeat' },
    { kind: 'rework', label: 'Rework block' },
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
  contract('slack.post_message', 'slack', 'write', { title: 'Slack: post a message' }),
  contract('linear.read_issues', 'linear', 'read', { title: 'Linear: read issues' }),
  contract('agnes.query', 'agnes', 'read', { title: 'Agnes data: run a fixed query' }),
  contract('email.send', 'agnes', 'write', {
    title: 'Email: send in a person’s name',
    requires_person_approval: true,
  }),
  contract('agent.start', 'agnes', 'write', { title: 'Agent: start a run', via: 'agent_step' }),
  contract('app.run_job', 'agnes', 'write', { title: 'Service app: run its job' }),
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
  it('offers every kind, with the actions grouped by provider and writes marked', () => {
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
    const actions = menu[2]!.items ?? []
    expect(labels(actions)).toEqual([
      'Agnes data: run a fixed query',
      'Email: send in a person’s name (needs a person’s approval)',
      'Linear: read issues',
      'Slack: post a message (needs an approval)',
    ])
    expect(actions.map((item) => item.separator === true)).toEqual([false, false, true, true])
    actions[3]!.onSelect?.()
    expect(onPick).toHaveBeenLastCalledWith('call', CONTRACTS[0])
    menu[3]!.onSelect?.()
    expect(onPick).toHaveBeenLastCalledWith('switch')
  })

  it('offers an instance workflow only its job, and only in its own list', () => {
    const onPick = vi.fn()
    const base = { catalogue: CATALOGUE, loading: false, contracts: CONTRACTS, onPick }
    const menu = kindMenu({ ...base, instance: true, root: true })
    expect(labels(menu)).toEqual(['Service app: run its job'])
    menu[0]!.onSelect?.()
    expect(onPick).toHaveBeenCalledWith('call', CONTRACTS[5])
    expect(kindMenu({ ...base, instance: true, root: false })).toEqual([
      expect.objectContaining({
        disabled: true,
        disabledReason: 'An instance workflow keeps all its steps in one list.',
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
    expect(labels(menu)).toEqual(['Move up', 'Move down', 'Move to…', 'Delete'])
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
