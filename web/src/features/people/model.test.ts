import { describe, expect, it } from 'vitest'
import {
  buildOrgTree,
  isExpanded,
  toggleExpanded,
  type OrgNode,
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
