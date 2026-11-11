import { describe, expect, it } from 'vitest'
import {
  buildOrgTree,
  isExpanded,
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
      confirmed_by_holder_at: null,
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
