import { describe, expect, it } from 'vitest'
import { responsibilityTextError } from './JobDescriptionDialog'
import {
  ANSWERS_HEADER,
  alsoOwnsEmpty,
  answersLabel,
  buildOrgTree,
  isExpanded,
  linesChain,
  linesMissing,
  linesVisible,
  personStatusLabel,
  mergeLines,
  type LinesAnswer,
  type LinesNode,
  rowChips,
  toggleExpanded,
  type CapabilityOut,
  type OrgNode,
  type PeopleSearchRow,
  type PersonRef,
  type UnitNode,
} from './model'

const ref = (email: string, name: string): PersonRef => ({ email, user_id: email, name })

function person(email: string, name: string, manager?: PersonRef): PeopleSearchRow {
  return {
    kind: 'person',
    key: email,
    name,
    email,
    user_id: email,
    in_directory: true,
    title: null,
    unit: 'Finance',
    unit_path: ['Finance'],
    manager: manager ?? null,
    accountable: null,
    under: null,
    responsibilities: [],
    matched_responsibility: null,
    agent_count: 0,
    agent: null,
  }
}

function agent(id: string, accountable: PersonRef, under?: string): PeopleSearchRow {
  return {
    kind: 'agent',
    key: id,
    name: id,
    email: null,
    user_id: null,
    in_directory: true,
    title: null,
    unit: 'Finance',
    unit_path: ['Finance'],
    manager: null,
    accountable,
    under: under ? { id: under, name: under } : null,
    responsibilities: [],
    matched_responsibility: null,
    agent_count: 0,
    agent: { description: null, role: null, status: 'ready', trust: null, needs: null },
  }
}

const childKeys = (node: OrgNode | undefined) => node?.children.map((child) => child.key) ?? []

describe('buildOrgTree', () => {
  const jana = ref('jana@example.com', 'Jana')
  const tomas = ref('tomas@example.com', 'Tomáš')
  const rows = [
    person(jana.email, 'Jana'),
    person(tomas.email, 'Tomáš', jana),
    agent('refund-monitor', tomas),
    agent('refund-checker', tomas, 'refund-monitor'),
    agent('stray', ref('gone@example.com', 'Gone')),
  ]

  it('places an agent under its parent agent, else under its accountable person', () => {
    const [root, stray] = buildOrgTree(rows)
    const tomasNode = root?.children.find((child) => child.key === 'p:tomas@example.com')
    const monitor = tomasNode?.children.find((child) => child.key === 'a:refund-monitor')
    expect(childKeys(root)).toEqual(['p:tomas@example.com'])
    expect(childKeys(tomasNode)).toEqual(['a:refund-monitor'])
    expect(childKeys(monitor)).toEqual(['a:refund-checker'])
    expect(stray?.key).toBe('a:stray')
  })

  it('never places an agent under a person who is not its accountable person', () => {
    const roots = buildOrgTree(rows)
    const top = roots.find((node) => node.key === 'p:jana@example.com')
    expect(childKeys(top)).not.toContain('a:stray')
    expect(roots.map((node) => node.key)).toContain('a:stray')
  })

  it('places the agents under a lead inside its agent-led unit, which sits under its lead agent', () => {
    const desk: UnitNode = {
      name: 'Refunds desk',
      unit_path: ['Finance', 'Refunds desk'],
      member_count: 0,
      agent_count: 1,
      children: [],
      kind: 'agent_led',
      unit_id: 'unit-1',
      lead: { id: 'refund-monitor', name: 'refund-monitor' },
      accountable: tomas,
    }
    const roots = buildOrgTree(rows, [desk])
    const tomasNode = roots[0]?.children.find((child) => child.key === 'p:tomas@example.com')
    const monitor = tomasNode?.children.find((child) => child.key === 'a:refund-monitor')
    const unit = monitor?.children.find((child) => child.key === 'u:unit-1')
    expect(roots.some((node) => node.key === 'u:unit-1')).toBe(false)
    expect(childKeys(tomasNode)).toEqual(['a:refund-monitor'])
    expect(childKeys(monitor)).toEqual(['u:unit-1'])
    expect(childKeys(unit)).toEqual(['a:refund-checker'])
  })
})

describe('expand state', () => {
  it('opens a collapsed agent on the first toggle and closes an open person on the first toggle', () => {
    const agentNode = { key: 'a:refund-monitor', kind: 'agent' as const }
    const personNode = { key: 'p:tomas@example.com', kind: 'person' as const }
    expect(isExpanded({}, agentNode)).toBe(false)
    expect(isExpanded(toggleExpanded({}, agentNode), agentNode)).toBe(true)
    expect(isExpanded({}, personNode)).toBe(true)
    expect(isExpanded(toggleExpanded({}, personNode), personNode)).toBe(false)
  })
})

describe('search row chips', () => {
  it('leads with a matched confirmed capability ahead of a matched Responsibility', () => {
    const holder = ref('petra@example.com', 'Petra Svobodová')
    const capability: CapabilityOut = {
      id: 'cap_1',
      name: 'Stripe reconciliation',
      description: null,
      state: 'confirmed',
      holder: { kind: 'person', person: holder, agent: null, accountable: holder },
      topic: null,
      confirmations: 3,
      kinds: [],
      last_evidence_at: null,
      holder_agreed_at: null,
      mine: false,
    }
    const row: PeopleSearchRow = {
      ...person(holder.email, 'Petra Svobodová'),
      responsibilities: [
        { text: 'Month-end close', note: null, cadence: null },
        { text: 'Stripe payouts', note: null, cadence: null },
      ],
      matched_responsibility: 1,
      capabilities: [capability],
      matched_capability: 0,
    }
    expect(
      rowChips(row).map((chip) => [chip.kind, chip.text, chip.matched, chip.confirmed]),
    ).toEqual([
      ['capability', 'Stripe reconciliation', true, true],
      ['responsibility', 'Stripe payouts', true, false],
    ])
  })
})

function line(
  id: string,
  name: string,
  parent: string | null,
  count: number,
  included: boolean,
): LinesNode {
  return {
    id,
    kind: id.startsWith('agent:') ? 'agent' : 'person',
    name,
    email: null,
    user_id: null,
    title: null,
    unit: null,
    unit_path: null,
    parent_id: parent,
    root_reason: parent ? null : 'no_manager',
    level: 0,
    children_count: count,
    descendants_count: count,
    children_included: included,
    agent: null,
  }
}

const answer = (nodes: LinesNode[]): LinesAnswer => ({
  nodes,
  root_ids: [],
  roots_total: 0,
  focus_id: null,
  total: nodes.length,
  outside_directory_count: 0,
  directory_empty: false,
  viewer_outside_directory: false,
})

const at = (...answers: LinesAnswer[]) => answers.map((a, index) => ({ answer: a, at: index + 1 }))

describe('mergeLines', () => {
  const chain = answer([
    line('person:ceo', 'Ceo', null, 3, false),
    line('person:zed', 'Žofie', 'person:ceo', 1, true),
    line('person:kid', 'Kid', 'person:zed', 0, true),
  ])
  const branch = answer([
    line('person:ceo', 'Ceo', null, 3, true),
    line('agent:bot', 'Bot', 'person:ceo', 0, true),
    line('person:zed', 'Žofie', 'person:ceo', 1, false),
    line('person:ann', 'ann', 'person:ceo', 0, true),
  ])

  it('opens a branch on top of a chain and keeps what each answer knew', () => {
    const before = mergeLines(at(chain))
    expect(linesMissing(before.nodes.get('person:ceo')!, before)).toBe(2)
    const tree = mergeLines(at(chain, branch))
    expect(tree.roots).toEqual(['person:ceo'])
    expect(tree.children.get('person:ceo')).toEqual(['person:ann', 'person:zed', 'agent:bot'])
    expect(tree.nodes.get('person:zed')?.children_included).toBe(true)
    expect(linesMissing(tree.nodes.get('person:ceo')!, tree)).toBe(0)
    expect(linesChain(tree, 'person:kid')).toEqual(['person:ceo', 'person:zed', 'person:kid'])
  })

  it('lists only the rows under open nodes, and a node whose parent is not loaded is a root', () => {
    const tree = mergeLines(at(chain, branch))
    const open = new Set(['person:ceo'])
    expect(linesVisible(tree, (id) => open.has(id))).toEqual([
      'person:ceo',
      'person:ann',
      'person:zed',
      'agent:bot',
    ])
    const alone = mergeLines(at(answer([line('person:zed', 'Žofie', 'person:ceo', 1, true)])))
    expect(alone.roots).toEqual(['person:zed'])
  })

  it('takes the newest answer for a node and keeps both sides of a manager swap', () => {
    const older = answer([
      line('person:ceo', 'Ceo', null, 1, true),
      line('person:b', 'B', 'person:ceo', 1, true),
      line('person:a', 'A', 'person:b', 0, true),
    ])
    const newer = answer([line('person:b', 'B', 'person:a', 0, true)])
    const tree = mergeLines([
      { answer: newer, at: 2 },
      { answer: older, at: 1 },
    ])
    expect(tree.nodes.get('person:b')?.parent_id).toBe('person:a')
    expect(new Set(linesVisible(tree, () => true))).toEqual(
      new Set(['person:ceo', 'person:a', 'person:b']),
    )
  })
})

describe('wording of the People card and list', () => {
  it('speaks to the reader on their own card', () => {
    expect(alsoOwnsEmpty({ is_self: true }, 'Alice')).toBe(
      'Nothing else in Agnes names you as its owner yet.',
    )
    expect(alsoOwnsEmpty({ is_self: false }, 'Alice')).toBe(
      'Nothing else in Agnes names Alice as its owner yet.',
    )
  })

  it('names the list column after what it holds', () => {
    expect(answersLabel([{ kind: 'responsibility' }])).toBe('Responsibilities')
    expect(answersLabel([{ kind: 'capability' }, { kind: 'responsibility' }])).toBe(ANSWERS_HEADER)
  })

  it('does not call an untouched Responsibility row an error', () => {
    expect(responsibilityTextError('', {})).toBeUndefined()
    expect(responsibilityTextError('', { note: 'monthly' })).toBe('Say what you answer for.')
    expect(responsibilityTextError('Close', {})).toBeUndefined()
  })
})

describe('personStatusLabel', () => {
  it('says No longer active, names the provider and date, and is silent for an active person', () => {
    expect(personStatusLabel({ status: 'deactivated' })).toBe('No longer active')
    expect(
      personStatusLabel({
        status: 'not_reported',
        not_reported_by: 'Okta',
        not_reported_since: '2026-11-02T08:00:00Z',
      }),
    ).toBe('Not reported by Okta since 2 Nov 2026')
    expect(personStatusLabel({ status: 'active' })).toBeNull()
    expect(personStatusLabel({})).toBeNull()
  })
})
