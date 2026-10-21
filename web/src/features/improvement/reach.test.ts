import { describe, expect, it } from 'vitest'
import { isUnknownDomain } from './format'
import { describeReach } from './reach'
import { unsharedDomains } from './unshared'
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
    expect(reach.text).toContain('Finance readers')
    expect(reach.text).toContain('Sales')
  })

  it('says a group scope is narrowed by a domain', () => {
    const reach = describeReach(
      shared({ kind: 'groups', groups: ['Sales'], narrowed_by: ['md_fin'] }),
      domains,
    )
    expect(reach.text).toContain('Sales')
    expect(reach.text).toContain('Finance')
  })

  it('gives the reason and the fix for an unshared domain', () => {
    const reach = describeReach(
      shared({ kind: 'admins_only', unshared_domains: ['md_fin'] }),
      domains,
    )
    expect(reach.text).toBe('Admins only')
    expect(reach.reason).toContain('Finance')
    expect(reach.fixDomainId).toBe('md_fin')
  })

  it('names an unknown unshared domain without a fix link', () => {
    const reach = describeReach(
      shared({ kind: 'admins_only', unshared_domains: ['md_gone'] }),
      domains,
    )
    expect(reach.reason).not.toContain('md_gone')
    expect(reach.fixDomainId).toBeNull()
  })

  it('pluralises several unshared domains', () => {
    const reach = describeReach(
      shared({ kind: 'admins_only', unshared_domains: ['md_fin', 'md_ops'] }),
      domains,
    )
    expect(reach.reason).toContain('Finance')
    expect(reach.reason).toContain('Operations')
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

  it('does not flag an id when the catalog may be truncated', () => {
    const many = Array.from({ length: 200 }, (_, i) => ({
      id: `md_${i}`,
      name: `D${i}`,
      slug: `d${i}`,
    }))
    expect(isUnknownDomain(many, 'md_elsewhere')).toBe(false)
  })

  it('offers the Access fix to a viewer who can open Access and withholds it otherwise', () => {
    const unshared = shared({ kind: 'admins_only', unshared_domains: ['md_fin'] })
    expect(describeReach(unshared, domains, false, true).fixDomainId).toBe('md_fin')
    expect(describeReach(unshared, domains, false, false).fixDomainId).toBeNull()
  })

  it('asks nobody to share a domain that no longer exists', () => {
    const gone = shared({ kind: 'admins_only', unshared_domains: ['md_gone'] })
    const asked = describeReach(gone, domains, false, false).reason
    const neutral = describeReach(gone, domains, false, true).reason
    expect(asked).toBe(neutral)
  })
})

describe('unsharedDomains', () => {
  const row = (unshared_domains: string[], kind: 'admins_only' | 'groups' = 'admins_only') => ({
    shared_with: shared({ kind, unshared_domains }),
  })

  it('names each unshared domain once and counts only proposals that reach admins alone', () => {
    const result = unsharedDomains(
      [row(['md_ops']), row(['md_fin', 'md_ops'], 'groups'), row([])],
      domains,
    )
    expect(result.domains.map((domain) => domain.name)).toEqual(['Finance', 'Operations'])
    expect(result.adminsOnlyCount).toBe(1)
  })

  it('leaves out a domain the catalog does not know', () => {
    expect(unsharedDomains([row(['md_gone'])], domains)).toEqual({
      domains: [],
      adminsOnlyCount: 0,
    })
  })
})
