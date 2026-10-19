import { describe, expect, it } from 'vitest'
import { nextStep } from './format'
import type { Domain } from './types'

const domains: Domain[] = [{ id: 'md_fin', name: 'Finance', slug: 'finance' }]

const proposal = (unshared: string[]) => ({
  status: 'unverified',
  evaluation: null,
  shared_with: {
    kind: 'admins_only' as const,
    groups: [],
    unshared_domains: unshared,
    narrowed_by: [],
  },
  directive_findings: [],
  retargeted_from: null,
  target_kind: 'memory',
})

describe('nextStep for an unshared domain', () => {
  it('names a known domain and links to Access', () => {
    const step = nextStep(proposal(['md_fin']), domains)
    expect(step?.label).toContain('Finance')
    expect(step?.href).toContain('md_fin')
  })

  it('never shows the raw id of an unknown domain and does not link', () => {
    const step = nextStep(proposal(['md_gone']), domains)
    expect(`${step?.label} ${step?.detail}`).not.toContain('md_gone')
    expect(step?.href).toBeUndefined()
  })

  it('skips an unknown domain when a known one is also unshared', () => {
    const step = nextStep(proposal(['md_gone', 'md_fin']), domains)
    expect(step?.label).toContain('Finance')
    expect(step?.detail).not.toContain('md_gone')
  })

  it('asks an admin to share the domain when the viewer cannot open Access', () => {
    const step = nextStep(proposal(['md_fin']), domains, false)
    expect(step?.label).toBe('Ask an admin to share Finance')
    expect(step?.detail).toContain('Ask an admin to share Finance')
    expect(step?.href).toBeUndefined()
  })
})
