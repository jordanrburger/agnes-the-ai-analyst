import { describe, expect, it } from 'vitest'
import { isUnknownDomain } from './format'
import { describeReach } from './reach'
import type { Domain } from './types'

const domains: Domain[] = [
  { id: 'md_fin', name: 'Finance', slug: 'finance' },
  { id: 'md_ops', name: 'Operations', slug: 'operations' },
]

const shared = (overrides: Partial<Parameters<typeof describeReach>[0]> = {}) => ({
  kind: 'everyone' as const,
  groups: [],
  unshared_domains: [],
  narrowed_by: [],
  ...overrides,
})

describe('describeReach', () => {
  it('says Everyone with no reason', () => {
    expect(describeReach(shared(), domains)).toEqual({
      text: 'Everyone',
      reason: null,
      fixDomainId: null,
    })
  })

  it('names the groups that read the domain', () => {
    const reach = describeReach(
      shared({ kind: 'groups', groups: ['Finance readers', 'Sales'] }),
      domains,
    )
    expect(reach.text).toBe('Finance readers, Sales')
  })

  it('says a group scope is narrowed by a domain', () => {
    const reach = describeReach(
      shared({ kind: 'groups', groups: ['Sales'], narrowed_by: ['md_fin'] }),
      domains,
    )
    expect(reach.text).toBe('Sales, only those who can read Finance')
  })

  it('gives the reason and the fix for an unshared domain', () => {
    const reach = describeReach(
      shared({ kind: 'admins_only', unshared_domains: ['md_fin'] }),
      domains,
    )
    expect(reach).toEqual({
      text: 'Admins only',
      reason: "Finance isn't shared with any group",
      fixDomainId: 'md_fin',
    })
  })

  it('names an unknown unshared domain without a fix link', () => {
    const reach = describeReach(
      shared({ kind: 'admins_only', unshared_domains: ['md_gone'] }),
      domains,
    )
    expect(reach.reason).toBe("Unknown domain isn't shared with any group")
    expect(reach.fixDomainId).toBeNull()
  })

  it('pluralises several unshared domains', () => {
    const reach = describeReach(
      shared({ kind: 'admins_only', unshared_domains: ['md_fin', 'md_ops'] }),
      domains,
    )
    expect(reach.reason).toBe("Finance, Operations aren't shared with any group")
  })

  it('says admins only without a reason when no domain explains it', () => {
    expect(describeReach(shared({ kind: 'admins_only' }), domains).reason).toBeNull()
  })

  it('says no one for a retired item', () => {
    expect(
      describeReach(shared({ kind: 'admins_only', unshared_domains: ['md_fin'] }), domains, true),
    ).toEqual({
      text: 'No one (retired)',
      reason: null,
      fixDomainId: null,
    })
  })

  it('keeps long group names whole', () => {
    const name = 'Very long group name '.repeat(8).trim()
    expect(describeReach(shared({ kind: 'groups', groups: [name] }), domains).text).toBe(name)
  })
})

describe('isUnknownDomain', () => {
  it('flags an id the domain list lacks', () => {
    expect(isUnknownDomain(domains, 'md_gone')).toBe(true)
    expect(isUnknownDomain(domains, 'md_fin')).toBe(false)
  })

  it('does not flag anything before the domains load', () => {
    expect(isUnknownDomain([], 'md_fin')).toBe(false)
  })
})
