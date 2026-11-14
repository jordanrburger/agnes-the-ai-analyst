import { describe, expect, it } from 'vitest'
import { responsibilityTextError } from './JobDescriptionDialog'
import {
  ANSWERS_HEADER,
  alsoOwnsEmpty,
  answersLabel,
  linesChain,
  linesMissing,
  linesVisible,
  personStatusLabel,
  mergeLines,
  type LinesAnswer,
  type LinesNode,
  rowChips,
  type CapabilityOut,
  type PeopleSearchRow,
  type PersonRef,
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
