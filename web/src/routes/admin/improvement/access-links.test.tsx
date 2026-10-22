import { screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { json, proposal, renderAt, stubFetch } from '../../../features/improvement/testing/harness'

stubFetch()

const unshared = proposal({
  status: 'unverified',
  domain_ids: ['md_finance'],
  shared_with: {
    kind: 'admins_only',
    groups: [],
    unshared_domains: ['md_finance'],
    narrowed_by: [],
  },
})

const linksTo = (fragment: string) =>
  screen.queryAllByRole('link').filter((link) => link.getAttribute('href')?.includes(fragment))

const proposalRoutes = (body: Record<string, unknown>) => ({
  'GET /api/memory/proposals/prop_1': () => json({ ...body, evidence: [], verification: null }),
  'GET /api/memory/checks': () => json({ checks: [] }),
})

describe('Access links on the improvement pages', () => {
  const list = { 'GET /api/memory/proposals': () => json({ proposals: [unshared] }) }

  it('gives an admin a link to Access in the list', async () => {
    renderAt('/admin/improvement', list, { isAdmin: true })
    await screen.findAllByRole('link', { name: /Finance|Bench/ })
    expect(linksTo('/admin/access').length).toBeGreaterThan(0)
  })

  it('gives a curator no link to Access in the list', async () => {
    renderAt('/admin/improvement', list, { isAdmin: false })
    await screen.findAllByRole('link', { name: /Bench/ })
    expect(linksTo('/admin/access')).toHaveLength(0)
  })

  it('gives a curator no link to Access on the proposal page', async () => {
    renderAt('/admin/improvement/proposals/prop_1', proposalRoutes(unshared), { isAdmin: false })
    await screen.findByText('Bench')
    expect(linksTo('/admin/access')).toHaveLength(0)
  })

  it('sends a metric owner back to Metrics, not to the admin-only Source gaps', async () => {
    const gap = proposal({
      target_kind: 'source_gap',
      gap_kind: 'fix',
      status: 'unverified',
      evidence_withheld: true,
      routed_to: { to: 'metric_owner', metric_id: 'm', owner_user_id: 'u', owner_name: 'Ada' },
    })
    renderAt('/admin/improvement/proposals/prop_1', proposalRoutes(gap), { isAdmin: false })
    await screen.findByText('Bench')
    expect(linksTo('/metric-catalog').length).toBeGreaterThan(0)
    expect(linksTo('/source-gaps')).toHaveLength(0)
  })
})
