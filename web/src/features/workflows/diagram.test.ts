import { describe, expect, it } from 'vitest'
import { layoutFlow } from '../../patterns/flowLayout'
import {
  AFTER_DECISION,
  diagramModel,
  nodeForIssue,
  overlayFor,
  stepAnchor,
  WORKFLOW_LANES,
} from './diagram'
import { summarizeSteps } from './present'
import { DEFINITION_V2 } from './testing/fixtures'

function graphOf(definition: Parameters<typeof diagramModel>[0]) {
  const model = diagramModel(definition)
  const { nodes, edges } = model
  const byTitle = (title: string) => nodes.find((n) => n.title === title)!
  const next = (from: string) => [
    ...edges.filter((e) => e.from === from).map((e) => e.to),
    ...(nodes.find((n) => n.id === from)?.scope === 'branch'
      ? nodes.filter((n) => n.parent === from && n.shape !== 'slot').map((n) => n.id)
      : []),
  ]
  const intoBranch = (title: string) =>
    edges.find((e) => e.to === nodes.find((n) => n.title === title)!.parent)
  const reaches = (from: string, to: string, seen = new Set<string>()): boolean => {
    if (from === to) return true
    if (seen.has(from)) return false
    seen.add(from)
    return next(from).some((n) => reaches(n, to, seen))
  }
  return { ...model, byTitle, next, reaches, intoBranch }
}

describe('diagramModel', () => {
  it('draws each kind of step as its own card, a decision as a pill and an approval on its action', () => {
    const g = graphOf(DEFINITION_V2)
    expect(g.byTitle('Read')).toMatchObject({ shape: 'card', tone: 'agent', kindLabel: 'Agent' })
    expect(g.byTitle('Ask')).toMatchObject({ shape: 'card', tone: 'person' })
    expect(g.byTitle('Decide?')).toMatchObject({ shape: 'pill', glyph: 'decision' })
    const notify = g.byTitle('Notify')
    expect(notify).toMatchObject({
      tone: 'action',
      kindLabel: 'Slack',
      note: 'Approved by: Person',
    })
    expect(notify.logo).toBeUndefined()
    expect(g.nodes.some((n) => n.shape === 'gate')).toBe(false)
    expect(g.info.get(notify.noteTarget!)).toMatchObject({ stepKey: 'notify', gate: true })
  })

  it('names the Agnes calls by what they do instead of the product name', () => {
    const g = graphOf({
      do: [
        { customers: { call: 'agnes.query', input: { sql: 'select 1' } } },
        { background: { call: 'agnes.search_collection', input: { query: 'x' } } },
        { pages: { call: 'web.fetch', input: { urls: ['https://example.com/'] } } },
      ],
    } as never)
    expect(g.byTitle('Customers').kindLabel).toBe('Data query')
    expect(g.byTitle('Background').kindLabel).toBe('Collection search')
    expect(g.byTitle('Pages').kindLabel).toBe('Web page read')
  })

  it('labels each branch of a decision in plain words and keeps the exact condition for the tooltip', () => {
    const g = graphOf(DEFINITION_V2)
    const labelled = g.edges.find(
      (e) => e.from === g.byTitle('Decide?').id && e.label !== 'otherwise',
    )!
    expect(labelled.label).toBe('Read: problem')
    expect(labelled.title).toBe('$read.output.problem == true')
  })

  it('keeps a step called root apart from the layout root', () => {
    const g = graphOf({ do: [{ root: { agent: 'a' } }] })
    expect(g.byTitle('Root').id).toBe('n:root')
    expect(g.nodes.every((n) => n.id.startsWith('n:'))).toBe(true)
  })

  it('says always and never for a plain true or false condition', () => {
    const g = graphOf({
      do: [
        {
          pick: {
            switch: [
              { when: true, do: [{ one: { agent: 'a' } }] },
              { when: false, do: [{ two: { agent: 'a' } }] },
            ],
          },
        },
      ],
    })
    expect(g.intoBranch('One')?.label).toBe('Always')
    expect(g.intoBranch('Two')?.label).toBe('Never')
  })

  it('calls a case without a condition an option', () => {
    const g = graphOf({
      do: [{ pick: { switch: [{ do: [{ one: { agent: 'a' } }] }, { default: 'end' }] } }],
    })
    expect(g.intoBranch('One')?.label).toBe('Option 1')
  })

  it('starts at a trigger card that says when it runs', () => {
    const g = graphOf(DEFINITION_V2)
    expect(g.nodes[0]).toMatchObject({
      kindLabel: 'Starts',
      title: 'Runs every 3 hours (counted from activation)',
    })
    expect(g.next(g.nodes[0]!.id)).toEqual([g.byTitle('Read').id])
  })

  it('ends the workflow where a switch defaults to end, and where there is no default', () => {
    const withEnd = graphOf(DEFINITION_V2)
    const decide = withEnd.byTitle('Decide?').id
    expect(withEnd.reaches(withEnd.byTitle('Ask').parent!, withEnd.byTitle('Notify').id)).toBe(true)
    const end = withEnd.byTitle('End')
    const closing = withEnd.nodes.find((n) => n.id === end.parent)!
    expect(closing).toMatchObject({ shape: 'group', title: 'otherwise', scope: 'branch' })
    expect(withEnd.next(decide)).toContain(closing.id)
    expect(withEnd.next(end.id)).toEqual([])
    expect(withEnd.next(closing.id)).toEqual([end.id])
    expect(withEnd.edges.find((e) => e.to === closing.id)?.label).toBe('otherwise')

    const noDefault = graphOf({
      do: [
        { pick: { switch: [{ when: 'a == 1', do: [{ one: { agent: 'a' } }] }] } },
        { after: { call: 'slack.post_message' } },
      ],
    })
    const pick = noDefault.byTitle('Pick?').id
    expect(noDefault.next(pick)).toContain(noDefault.byTitle('End').parent)
    expect(noDefault.next(pick)).not.toContain(noDefault.byTitle('After').id)
    expect(noDefault.reaches(noDefault.byTitle('One').parent!, noDefault.byTitle('After').id)).toBe(
      true,
    )
  })

  it('draws a fork and a loop as groups holding their steps, and leaves them as one', () => {
    const g = graphOf({
      do: [
        { fan: { fork: { left: { agent: 'a' }, right: { call: 'slack.post_message' } } } },
        {
          again: {
            for: { max_iterations: 3, do: [{ work: { agent: 'b' } }, { more: { agent: 'c' } }] },
          },
        },
        { last: { call: 'linear.create_comment' } },
      ],
    })
    const fan = g.byTitle('Fan')
    const again = g.byTitle('Again')
    expect(fan).toMatchObject({ shape: 'group', detail: 'at the same time' })
    expect(again).toMatchObject({ shape: 'group', detail: 'repeat up to 3 times' })
    expect(g.byTitle('Left').parent).toBe(fan.id)
    expect(g.byTitle('Right').parent).toBe(fan.id)
    expect(g.byTitle('Work').parent).toBe(again.id)
    expect(g.next(g.byTitle('Work').id)).toEqual([g.byTitle('More').id])
    expect(g.next(fan.id)).toEqual([again.id])
    expect(g.next(again.id)).toEqual([g.byTitle('Last').id])
    expect(g.edges.find((e) => e.from === again.id)?.label).toBe('when done')
  })

  it('keeps an end inside the group it belongs to', () => {
    const g = graphOf({
      do: [
        {
          again: {
            for: { max_iterations: 2, do: [{ check: { switch: [{ default: 'end' }] } }] },
          },
        },
      ],
    })
    const closing = g.nodes.find((n) => n.id === g.byTitle('End').parent)!
    expect(closing.parent).toBe(g.byTitle('Again').id)
  })

  it('draws a nested workflow as a stacked card and an empty group without failing', () => {
    const g = graphOf({
      do: [{ child: { workflow: 'weekly-report' } }, { loop: { for: { max_iterations: 2 } } }],
    })
    expect(g.byTitle('Child')).toMatchObject({ shape: 'stack', detail: 'weekly-report' })
    expect(g.byTitle('Loop').shape).toBe('group')
  })

  it('keeps hostile text as plain text and clipped', () => {
    const g = graphOf({
      do: [
        { 'x"]; click n0 call alert(1)': { agent: 'a', task: `"> <script>${'y'.repeat(300)}` } },
      ],
    })
    const card = g.nodes[1]!
    expect(card.detail!.length).toBeLessThanOrEqual(88)
    expect(card.title.length).toBeLessThanOrEqual(56)
  })

  it('gives every step the description path the list below uses', () => {
    const g = graphOf(DEFINITION_V2)
    const paths = summarizeSteps(DEFINITION_V2).map((s) => s.path)
    const drawn = [...g.info.values()].filter((i) => i.stepKey).map((i) => i.path)
    for (const path of drawn) expect(paths).toContain(path)
    expect(stepAnchor('Decide › Ask')).toBe('workflow-step-Decide_20_E2_80_BA_20Ask')
    expect(stepAnchor('a_b')).not.toBe(stepAnchor('a__b'))
    expect(stepAnchor('a b')).not.toBe(stepAnchor('a-b'))
  })
})

const EVERY_LIST = {
  do: [
    { draft: { agent: 'a', title: 'Draft summary' } },
    {
      route: {
        switch: [
          { when: true, do: [{ send: { call: 'slack.post_message', approval: 'person' } }] },
          { default: [{ log: { agent: 'b' } }] },
        ],
      },
    },
    { fan: { fork: { left: { do: [{ one: { agent: 'a' } }] }, right: { agent: 'c' } } } },
    { again: { for: { max_iterations: 2, do: [{ work: { agent: 'b' } }] } } },
    { fix: { rework: { max_repeats: 2, do: [{ redo: { agent: 'b' } }] } } },
    { bundle: { do: [{ inner: { agent: 'b' } }] } },
  ],
}

describe('editing addresses', () => {
  const idOf = (model: ReturnType<typeof diagramModel>, key: string, gate = false) =>
    [...model.info].find(([, i]) => i.stepKey === key && Boolean(i.gate) === gate)![0]

  it('offers a slot first, between and last in every kind of list, and none inside a single-step branch', () => {
    const { slots } = diagramModel(EVERY_LIST)
    expect(slots.map((s) => [s.list.owner, s.list.part, s.after])).toEqual([
      [null, 'do', null],
      [null, 'do', 'draft'],
      ['route', 'case:0', null],
      ['route', 'case:0', 'send'],
      ['route', 'default', null],
      ['route', 'default', 'log'],
      [null, 'do', 'route'],
      ['left', 'do', null],
      ['left', 'do', 'one'],
      [null, 'do', 'fan'],
      ['again', 'do', null],
      ['again', 'do', 'work'],
      [null, 'do', 'again'],
      ['fix', 'do', null],
      ['fix', 'do', 'redo'],
      [null, 'do', 'fix'],
      ['bundle', 'do', null],
      ['bundle', 'do', 'inner'],
      [null, 'do', 'bundle'],
    ])
    expect(slots[0]).toMatchObject({ id: 'slot::do:^', label: 'Add a step at the start' })
    expect(slots[1]).toMatchObject({
      id: 'slot::do:draft',
      label: 'Add a step after “Draft summary”',
    })
    expect(slots[2]?.id).toBe('slot:route:case:0:^')
    expect(slots[10]?.label).toBe('Add a step at the start of “Again”')
  })

  it('has no default slot when the default ends the workflow', () => {
    const { slots } = diagramModel({
      do: [
        {
          pick: {
            switch: [{ when: 'a == 1', do: [{ one: { agent: 'a' } }] }, { default: 'end' }],
          },
        },
      ],
    })
    expect(slots.some((s) => s.list.part === 'default')).toBe(false)
  })

  it('puts a slot between two steps on their connector and keeps the others as nodes, in edit mode', () => {
    const plain = diagramModel(EVERY_LIST)
    expect(plain.nodes.some((n) => n.shape === 'slot')).toBe(false)
    expect(plain.edges.some((e) => e.insert || e.to.startsWith('slot:'))).toBe(false)
    const model = diagramModel(EVERY_LIST, { edit: true })
    const kept = model.nodes.filter((n) => n.shape === 'slot').map((n) => n.id)
    const onEdges = model.edges.flatMap((e) => (e.insert ? [e.insert.id] : []))
    expect(new Set([...kept, ...onEdges])).toEqual(new Set(plain.slots.map((s) => s.id)))
    expect(kept.some((id) => onEdges.includes(id))).toBe(false)
    const first = model.edges.find((e) => e.from === model.nodes[0]!.id)
    expect(first?.to).toBe(idOf(model, 'draft'))
    expect(first?.insert?.id).toBe('slot::do:^')
    expect(first?.insert?.label).toBe('Add a step at the start')
    const always = model.edges.find((e) => e.label === 'Always')
    expect(model.nodes.find((n) => n.id === always?.to)).toMatchObject({ scope: 'branch' })
    expect(model.nodes.find((n) => n.id === 'slot:route:case:0:^')?.parent).toBe(always?.to)
    const joined = model.edges.find((e) => e.insert?.id === 'slot::do:route')
    expect(model.nodes.find((n) => n.id === joined?.from)?.title).toBe(AFTER_DECISION)
    expect(model.nodes.find((n) => n.id === 'slot:again:do:^')?.parent).toBe(idOf(model, 'again'))
    expect(model.nodes.find((n) => n.id === 'slot:left:do:one')?.parent).toBe(idOf(model, 'fan'))
  })

  it('makes groups and the start selectable only in edit mode', () => {
    const plain = diagramModel(EVERY_LIST)
    const model = diagramModel(EVERY_LIST, { edit: true })
    for (const key of ['fan', 'again', 'fix']) {
      expect(plain.nodes.find((n) => n.id === idOf(plain, key))?.openable).toBeUndefined()
      expect(model.nodes.find((n) => n.id === idOf(model, key))?.openable).toBe(true)
    }
    expect(plain.nodes[0]?.openable).toBeUndefined()
    expect(model.nodes[0]?.openable).toBe(true)
  })

  it('makes groups and the start selectable for reading, without the slots', () => {
    const model = diagramModel(EVERY_LIST, { selectable: true })
    for (const key of ['fan', 'again', 'fix'])
      expect(model.nodes.find((n) => n.id === idOf(model, key))?.openable).toBe(true)
    expect(model.nodes[0]?.openable).toBe(true)
    expect(model.nodes.some((n) => n.shape === 'slot')).toBe(false)
    expect(model.slots.length).toBeGreaterThan(0)
  })

  it('records each step at the path the validator reports it under', () => {
    const model = diagramModel(EVERY_LIST)
    const at = (key: string) => model.info.get(idOf(model, key))?.validatorPath
    expect(at('draft')).toBe('do[0].draft')
    expect(at('route')).toBe('do[1].route')
    expect(at('send')).toBe('do[1].route.switch[0].do[0].send')
    expect(model.info.get(idOf(model, 'send', true))?.validatorPath).toBeUndefined()
    expect(at('log')).toBe('do[1].route.switch[1].default[0].log')
    expect(at('one')).toBe('do[2].fan.fork.left.do[0].one')
    expect(at('right')).toBe('do[2].fan.fork.right')
    expect(at('work')).toBe('do[3].again.for.do[0].work')
    expect(at('redo')).toBe('do[4].fix.rework.do[0].redo')
    expect(at('inner')).toBe('do[5].bundle.do[0].inner')
  })

  it('finds the card of the deepest step an issue falls inside', () => {
    const model = diagramModel(EVERY_LIST)
    expect(nodeForIssue(model, 'do[0].draft.agent')).toBe(idOf(model, 'draft'))
    expect(nodeForIssue(model, 'do[1].route.switch[0].when')).toBe(idOf(model, 'route'))
    expect(nodeForIssue(model, 'do[1].route.switch[0].do[0].send.input.channel')).toBe(
      idOf(model, 'send'),
    )
    expect(nodeForIssue(model, 'do[1].route.switch[0].do[0].send.approval')).toBe(
      idOf(model, 'send'),
    )
    expect(nodeForIssue(model, 'do[1].route.switch[0].do[0].sender')).toBe(idOf(model, 'route'))
    expect(nodeForIssue(model, 'do[3].again.for.max_iterations')).toBe(idOf(model, 'again'))
    expect(nodeForIssue(model, 'do[2].fan.fork.left.do')).toBe(idOf(model, 'fan'))
    expect(nodeForIssue(model, 'do[5].bundle.do')).toBeNull()
    expect(nodeForIssue(model, 'bindings.channel')).toBeNull()
  })

  it('shows a step title on its card and in its path, and falls back to the name', () => {
    const g = graphOf({
      do: [
        { draft: { agent: 'a', title: '  Draft summary ' } },
        { send: { call: 'slack.post_message', approval: 'person', title: 'Tell finance' } },
        { pick: { title: 'Is it urgent?', switch: [{ default: 'end' }] } },
        { plain: { agent: 'a', title: '   ' } },
      ],
    })
    expect(g.byTitle('Draft summary').kindLabel).toBe('Agent')
    expect(g.info.get(g.byTitle('Draft summary').id)?.path).toBe('Draft summary')
    expect(g.byTitle('Tell finance').note).toBe('Approved by: Person')
    expect(g.byTitle('Is it urgent?').shape).toBe('pill')
    expect(g.byTitle('Plain')).toBeTruthy()
  })
})

describe('overlayFor', () => {
  const g = graphOf(DEFINITION_V2)
  const idOf = (title: string) => g.byTitle(title).id
  const run = (...pairs: [string, string][]) =>
    overlayFor(
      g,
      pairs.map(([step_path, state]) => ({ step_path, state })),
    )

  it('marks nothing when the run has not reached any step', () => {
    expect(run()).toEqual({})
  })

  it('says finished, failed and running in the run vocabulary, and leaves unreached steps out', () => {
    const marks = run(['read', 'succeeded'], ['decide', 'succeeded'], ['ask', 'failed'])
    expect(marks[idOf('Read')]).toMatchObject({ label: 'Finished', finished: true })
    expect(marks[idOf('Ask')]).toMatchObject({ tone: 'failed', label: 'Failed' })
    expect(marks[g.nodes[0]!.id]).toMatchObject({ finished: true })
    expect(marks[idOf('Notify')]).toBeUndefined()
    expect(run(['read', 'running'])[idOf('Read')]).toMatchObject({ tone: 'running' })
  })

  it('shows a waiting or refused approval on the action itself', () => {
    expect(run(['notify', 'waiting_for_approval'])[idOf('Notify')]).toMatchObject({
      tone: 'needs-you',
    })
    expect(run(['notify', 'succeeded'])[idOf('Notify')]).toMatchObject({ finished: true })
    expect(run(['notify', 'rejected'])[idOf('Notify')]).toMatchObject({ tone: 'failed' })
    const decided = overlayFor(g, [
      { step_path: 'notify', state: 'failed', decision: { rejected: true } },
    ])
    expect(decided[idOf('Notify')]).toMatchObject({ tone: 'failed' })
  })

  it('marks a step the run stopped as stopped, not failed', () => {
    const marks = overlayFor(g, [
      { step_path: 'ask', state: 'failed', decision: { cancelled: true } },
    ])
    expect(marks[idOf('Ask')]).toMatchObject({ tone: 'stopped' })
  })

  it('marks an approved or unapproved step stopped when the run stopped it', () => {
    const marks = overlayFor(g, [
      { step_path: 'notify', state: 'failed', decision: { cancelled: true } },
    ])
    expect(marks[idOf('Notify')]).toMatchObject({ tone: 'stopped', label: 'Stopped' })
    const approved = overlayFor(g, [
      { step_path: 'notify', state: 'failed', decision: { cancelled: true }, approved: true },
    ])
    expect(approved[idOf('Notify')]).toMatchObject({ tone: 'stopped' })
  })

  it('takes the worst state when a step ran several times', () => {
    const marks = run(['read', 'succeeded'], ['read', 'failed'], ['read', 'succeeded'])
    expect(marks[idOf('Read')]).toMatchObject({ tone: 'failed' })
  })

  it('marks a skipped step as skipped, not as missing', () => {
    expect(run(['read', 'skipped'])[idOf('Read')]).toMatchObject({ skipped: true })
  })
})

describe('workflow lanes', () => {
  const lanesOf = (definition: Parameters<typeof diagramModel>[0]) => {
    const { nodes } = diagramModel(definition)
    return nodes.map((n) => [n.kindLabel === 'Approval' ? 'Approval' : n.title, n.lane])
  }

  it('names the lanes top to bottom', () => {
    expect(WORKFLOW_LANES.map((lane) => lane.label)).toEqual([
      'People',
      'Agents',
      'Checks',
      'Agnes data',
      'Artifacts',
      'Actions',
    ])
  })

  it('files an Agnes data or Artifacts action in its own lane', () => {
    const actions = new Map([
      ['agnes.query', { title: 'Run a fixed query', icon: 'data', service: 'Agnes data' }],
      [
        'artifact.publish',
        { title: 'Publish a new version', icon: 'artifact', service: 'Artifacts' },
      ],
      ['slack.post_message', { title: 'Post a Slack message', icon: 'slack', service: 'Slack' }],
    ])
    const { nodes } = diagramModel(
      {
        do: [
          { read: { call: 'agnes.query' } },
          { publish: { call: 'artifact.publish' } },
          { send: { call: 'slack.post_message' } },
        ],
      },
      { actions },
    )
    const steps = nodes.filter((n) => ['Read', 'Publish', 'Send'].includes(n.title))
    expect(steps.map((n) => [n.title, n.lane])).toEqual([
      ['Read', 'data'],
      ['Publish', 'artifacts'],
      ['Send', 'actions'],
    ])
  })

  it('files each element by its category and keeps an approval on its action', () => {
    expect(
      lanesOf({
        do: [
          { think: { agent: 'a' } },
          { person: { human: 'p' } },
          { read: { call: 'agnes.query' } },
          { send: { call: 'slack.post_message', approval: 'person' } },
          { wire: { call: 'slack.post_message', approval: 'agent' } },
          { both: { call: 'slack.post_message', approval: ['agent', 'person'] } },
          { hand: { call: 'slack.post_message', approval: 'agent or person' } },
          { pick: { switch: [{ default: 'end' }] } },
          { once: { by: '$x.id' } },
          { child: { workflow: 'weekly' } },
        ],
      }),
    ).toEqual([
      ['Starts when someone runs it', 'people'],
      ['Think', 'agents'],
      ['Person', 'people'],
      ['Read', 'actions'],
      ['Send', 'actions'],
      ['Wire', 'actions'],
      ['Both', 'actions'],
      ['Hand', 'actions'],
      ['Pick?', 'checks'],
      ['otherwise', undefined],
      ['End', undefined],
      ['Once', 'checks'],
      ['Child', 'actions'],
    ])
  })

  it('leaves a scheduled start outside the lanes', () => {
    expect(lanesOf({ trigger: { schedule: 'every 3h' }, do: [] })[0]?.[1]).toBeUndefined()
  })

  it('leaves a webhook start outside the lanes', () => {
    expect(lanesOf({ trigger: { webhook: true }, do: [] })[0]?.[1]).toBeUndefined()
  })
})

describe('an app job step', () => {
  const definition = {
    workflow: 'demo',
    do: [
      {
        run_job: {
          call: 'app.run_job',
          input: { app: 'demo-sync', job: 'sync' },
          approval: 'none',
        },
      },
    ],
  }
  const names = new Map([['demo-sync', 'Demo sync']])

  it('names the job and the app on its card, with the app glyph and no initials', () => {
    const card = diagramModel(definition, { appNames: names }).nodes.find(
      (node) => node.id === 'n:run_job',
    )
    expect(card).toMatchObject({
      glyph: 'app',
      kindLabel: 'App job',
      title: 'Runs sync of Demo sync',
    })
    expect(card?.logo).toBeUndefined()
    const titled = { do: [{ run_job: { ...definition.do[0]!.run_job, title: 'Nightly sync' } }] }
    expect(diagramModel(titled).nodes.find((node) => node.id === 'n:run_job')).toMatchObject({
      title: 'Nightly sync',
      detail: 'Runs sync of demo-sync',
    })
  })

  it('says the same in the step list', () => {
    expect(summarizeSteps(definition, { appNames: names })[0]?.text).toBe(
      'Runs sync of Demo sync, no approval needed',
    )
  })
})

describe('an action step', () => {
  const definition = {
    do: [{ notify: { call: 'slack.post_message', input: {}, approval: 'none' } }],
  }
  const actions = new Map([
    ['slack.post_message', { title: 'Post a Slack message', icon: 'slack', service: 'Slack' }],
  ])

  it('draws its system’s icon and names the action, never initials', () => {
    const card = diagramModel(definition, { actions }).nodes.find((node) => node.id === 'n:notify')
    expect(card).toMatchObject({
      glyph: 'message',
      kindLabel: 'Slack',
      detail: 'Post a Slack message',
    })
    expect(card?.logo).toBeUndefined()
  })

  it('names the action in the step list', () => {
    const titles = new Map([['slack.post_message', 'Post a Slack message']])
    expect(summarizeSteps(definition, { actionTitles: titles })[0]?.text).toBe(
      'Post a Slack message, no approval needed',
    )
  })
})

describe('a switch branch that wraps onto a new row', () => {
  const definition = {
    do: [
      { ask: { human: 'someone', title: 'Ask' } },
      {
        approve: {
          title: 'Price fix approval',
          switch: [
            {
              when: '${ask.approved}',
              do: [
                {
                  draft: {
                    agent: 'analyst',
                    task: 'Draft new list prices',
                    title: 'Draft the list',
                  },
                },
                { stage: { call: 'artifact.write', title: 'Stage the new prices' } },
              ],
            },
            { default: 'end' },
          ],
        },
      },
    ],
  } as Parameters<typeof diagramModel>[0]

  it('frames each branch, joins them before what follows, and names the two add buttons apart', () => {
    const model = diagramModel(definition, { edit: true })
    const frame = model.nodes.find((n) => n.scope === 'branch' && n.shape === 'group')
    expect(frame).toBeDefined()
    const inside = model.nodes.filter((n) => n.parent === frame!.id).map((n) => n.title)
    expect(inside).toEqual(expect.arrayContaining(['Draft the list', 'Stage the new prices']))
    const after = model.nodes.find((n) => n.title === AFTER_DECISION)!
    expect(model.edges.filter((e) => e.to === after.id).map((e) => e.from)).toContain(frame!.id)
    const labels = model.slots.map((slot) => slot.label)
    expect(labels.filter((label) => label.startsWith('Add a step to “'))).toHaveLength(2)
    expect(labels).toContain('Add a step after the decision “Price fix approval”')
    const branchEnd = model.nodes.find(
      (n) => n.shape === 'slot' && n.title.includes('after “Stage'),
    )!
    const decisionAdd = model.nodes.find((n) => n.shape === 'slot' && n.scope === 'decision')!
    expect(branchEnd).toMatchObject({ scope: 'branch', parent: frame!.id })
    expect(decisionAdd.parent).toBeUndefined()
    expect(model.edges.some((e) => e.from === branchEnd.id && e.to === decisionAdd.id)).toBe(false)
  })

  it('wraps a whole decision onto the new row, its lines running only rightwards or down', async () => {
    const lead = ['one', 'two', 'three', 'four'].map((name) => ({
      [name]: { agent: 'analyst', task: `Do ${name}` },
    }))
    const long = {
      do: [...lead, ...(definition.do as unknown[])],
    } as Parameters<typeof diagramModel>[0]
    const model = diagramModel(long, { edit: true })
    const layout = await layoutFlow(model.nodes, model.edges, false, false, 1400)
    expect(layout.wrapped).toBe(true)
    const placed = new Map(layout.nodes.map((n) => [n.id, n]))
    const pill = model.nodes.find((n) => n.title === 'Price fix approval?')!
    const unit = model.nodes.filter((n) => n.unit === pill.id && n.shape === 'group')
    expect(unit).toHaveLength(2)
    const at = placed.get(pill.id)!
    for (const frame of unit) {
      const box = placed.get(frame.id)!
      expect(box.x).toBeGreaterThan(at.x + at.width)
      expect(box.y + box.height).toBeGreaterThan(at.y)
      expect(box.y).toBeLessThan(at.y + at.height + 200)
    }
    const inside = new Set([
      pill.id,
      ...model.nodes.filter((n) => n.unit === pill.id).map((n) => n.id),
    ])
    for (const edge of layout.edges.filter((e) => inside.has(e.from) && inside.has(e.to))) {
      for (let i = 1; i < edge.points.length; i++) {
        expect(edge.points[i]!.x).toBeGreaterThanOrEqual(edge.points[i - 1]!.x)
      }
    }
  })
})
