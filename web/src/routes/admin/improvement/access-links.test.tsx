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

const listRoutes = {
  'GET /api/memory/proposals': () => json({ proposals: [unshared] }),
}

describe('Access links on the improvement pages', () => {
  it('shows an admin the links to Access in the list', async () => {
    renderAt('/admin/improvement', listRoutes, { isAdmin: true })
    const [open] = await screen.findAllByRole('link', { name: 'Open Access' })
    expect(open).toHaveAttribute('href', expect.stringContaining('/admin/access'))
    expect(screen.getAllByRole('link', { name: 'Share Finance first' }).length).toBeGreaterThan(0)
  })

  it('tells a curator to ask an admin instead of linking to Access in the list', async () => {
    renderAt('/admin/improvement', listRoutes, { isAdmin: false })
    expect((await screen.findAllByText('Ask an admin to share Finance')).length).toBeGreaterThan(0)
    expect(screen.getAllByText(/Ask an admin to share Finance\./).length).toBeGreaterThan(0)
    expect(screen.queryByRole('link', { name: 'Open Access' })).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: /Share Finance first/ })).not.toBeInTheDocument()
  })

  it('keeps a curator on the proposal page without any link to Access', async () => {
    renderAt(
      '/admin/improvement/proposals/prop_1',
      {
        'GET /api/memory/proposals/prop_1': () =>
          json({ ...unshared, evidence: [], verification: null }),
        'GET /api/memory/checks': () => json({ checks: [] }),
      },
      { isAdmin: false },
    )
    expect((await screen.findAllByText(/Ask an admin to share Finance/)).length).toBeGreaterThan(0)
    expect(screen.queryByRole('link', { name: 'Open Access' })).not.toBeInTheDocument()
  })

  it('sends a metric owner back to Metrics, not to the admin-only Source gaps', async () => {
    const gap = proposal({
      target_kind: 'source_gap',
      gap_kind: 'fix',
      status: 'unverified',
      evidence_withheld: true,
      routed_to: { to: 'metric_owner', metric_id: 'm', owner_user_id: 'u', owner_name: 'Ada' },
    })
    renderAt(
      '/admin/improvement/proposals/prop_1',
      {
        'GET /api/memory/proposals/prop_1': () =>
          json({ ...gap, evidence: [], verification: null }),
        'GET /api/memory/checks': () => json({ checks: [] }),
      },
      { isAdmin: false },
    )
    expect(await screen.findByRole('link', { name: /Metrics/ })).toHaveAttribute(
      'href',
      '/metric-catalog',
    )
    expect(screen.queryByRole('link', { name: /Source gaps/ })).not.toBeInTheDocument()
  })
})
