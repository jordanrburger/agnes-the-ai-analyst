import { describe, expect, it } from 'vitest'
import { diagramModel, overlayFor, stepAnchor, WORKFLOW_LANES } from './diagram'
import { summarizeSteps } from './present'
import { DEFINITION_V2 } from './testing/fixtures'

function graphOf(definition: Parameters<typeof diagramModel>[0]) {
  const model = diagramModel(definition)
  const { nodes, edges } = model
  const byTitle = (title: string) => nodes.find((n) => n.title === title)!
  const next = (from: string) => edges.filter((e) => e.from === from).map((e) => e.to)
  const reaches = (from: string, to: string, seen = new Set<string>()): boolean => {
    if (from === to) return true
    if (seen.has(from)) return false
    seen.add(from)
    return next(from).some((n) => reaches(n, to, seen))
  }
  return { ...model, byTitle, next, reaches }
}

describe('diagramModel', () => {
  it('draws each kind of step as its own card, a decision as a pill and an approval as a gate', () => {
    const g = graphOf(DEFINITION_V2)
    expect(g.byTitle('Read')).toMatchObject({ shape: 'card', tone: 'agent', kindLabel: 'Agent' })
    expect(g.byTitle('Ask')).toMatchObject({ shape: 'card', tone: 'person' })
    expect(g.byTitle('Decide?')).toMatchObject({ shape: 'pill', glyph: 'decision' })
    expect(g.byTitle('Notify')).toMatchObject({ tone: 'action', kindLabel: 'Slack', logo: 'Slack' })
    const gate = g.byTitle('Person approves')
    expect(gate).toMatchObject({ shape: 'gate', detail: 'before Notify' })
    expect(g.next(gate.id)).toEqual([g.byTitle('Notify').id])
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
    expect(g.edges.find((e) => e.to === g.byTitle('One').id)?.label).toBe('Always')
    expect(g.edges.find((e) => e.to === g.byTitle('Two').id)?.label).toBe('Never')
  })

  it('calls a case without a condition an option', () => {
    const g = graphOf({
      do: [{ pick: { switch: [{ do: [{ one: { agent: 'a' } }] }, { default: 'end' }] } }],
    })
    expect(g.edges.find((e) => e.to === g.byTitle('One').id)?.label).toBe('Option 1')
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
    expect(withEnd.reaches(withEnd.byTitle('Ask').id, withEnd.byTitle('Person approves').id)).toBe(
      true,
    )
    const end = withEnd.byTitle('End')
    expect(withEnd.next(decide)).toContain(end.id)
    expect(withEnd.next(end.id)).toEqual([])
    expect(withEnd.edges.find((e) => e.to === end.id)?.label).toBe('otherwise')

    const noDefault = graphOf({
      do: [
        { pick: { switch: [{ when: 'a == 1', do: [{ one: { agent: 'a' } }] }] } },
        { after: { call: 'slack.post_message' } },
      ],
    })
    const pick = noDefault.byTitle('Pick?').id
    expect(noDefault.next(pick)).toContain(noDefault.byTitle('End').id)
    expect(noDefault.next(pick)).not.toContain(noDefault.byTitle('After').id)
    expect(noDefault.reaches(noDefault.byTitle('One').id, noDefault.byTitle('After').id)).toBe(true)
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
    expect(g.byTitle('End').parent).toBe(g.byTitle('Again').id)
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

  it('shows a waiting approval on the gate and not on the action', () => {
    const marks = run(['notify', 'waiting_for_approval'])
    expect(marks[idOf('Person approves')]).toMatchObject({ tone: 'needs-you' })
    expect(marks[idOf('Notify')]).toBeUndefined()
    const sent = run(['notify', 'succeeded'])
    expect(sent[idOf('Person approves')]).toMatchObject({ finished: true })
    expect(sent[idOf('Notify')]).toMatchObject({ finished: true })
    const refused = run(['notify', 'rejected'])
    expect(refused[idOf('Person approves')]).toMatchObject({ tone: 'failed' })
    expect(refused[idOf('Notify')]).toBeUndefined()
  })

  it('reads a refusal from the decision, so the gate shows it and the action stays unmarked', () => {
    const marks = overlayFor(g, [
      { step_path: 'notify', state: 'failed', decision: { rejected: true } },
    ])
    expect(marks[idOf('Person approves')]).toMatchObject({ tone: 'failed' })
    expect(marks[idOf('Notify')]).toBeUndefined()
  })

  it('marks a step the run stopped as stopped, not failed', () => {
    const marks = overlayFor(g, [
      { step_path: 'ask', state: 'failed', decision: { cancelled: true } },
    ])
    expect(marks[idOf('Ask')]).toMatchObject({ tone: 'stopped' })
  })

  it('marks an approval stopped, not finished or unreached, when the run stopped its step', () => {
    const marks = overlayFor(g, [
      { step_path: 'notify', state: 'failed', decision: { cancelled: true } },
    ])
    expect(marks[idOf('Person approves')]).toMatchObject({ tone: 'stopped', label: 'Stopped' })
    const approved = overlayFor(g, [
      { step_path: 'notify', state: 'failed', decision: { cancelled: true }, approved: true },
    ])
    expect(approved[idOf('Person approves')]).toMatchObject({ finished: true })
    expect(marks[idOf('Notify')]).toMatchObject({ tone: 'stopped' })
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

  it('names the four lanes top to bottom', () => {
    expect(WORKFLOW_LANES.map((lane) => lane.label)).toEqual([
      'People',
      'Agents',
      'Checks',
      'Actions',
    ])
  })

  it('files each element by its category and keeps the action apart from its approval', () => {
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
      ['Approval', 'people'],
      ['Send', 'actions'],
      ['Approval', 'checks'],
      ['Wire', 'actions'],
      ['Approval', 'checks'],
      ['Both', 'actions'],
      ['Approval', 'checks'],
      ['Hand', 'actions'],
      ['Pick?', 'checks'],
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
