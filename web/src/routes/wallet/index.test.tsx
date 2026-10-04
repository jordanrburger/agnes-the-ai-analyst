import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import {
  ADDRESS,
  FREEZE_RESULT,
  OVERVIEW_HALTED,
  OVERVIEW_V2 as OVERVIEW,
  WALLET_STATE,
} from '../../features/wallet/testing/fixtures'
import { bodyOf, json, renderAt, stubFetch } from '../../features/wallet/testing/harness'

stubFetch()

const PAGE = '/wallet'

describe('wallet sections', () => {
  it('each section has its own URL', async () => {
    renderAt(PAGE)
    const nav = await screen.findByRole('navigation', { name: 'Wallet sections' })
    const hrefs = Object.fromEntries(
      within(nav)
        .getAllByRole('link')
        .map((a) => [a.textContent, a.getAttribute('href')]),
    )
    expect(hrefs).toEqual({
      Overview: '/wallet',
      Purchases: '/wallet/purchases',
      Reconciliation: '/wallet/reconciliation',
      Allowances: '/wallet/allowances',
      Mandates: '/wallet/mandates',
      Merchants: '/wallet/merchants',
      Notices: '/wallet/notices',
      Settings: '/wallet/settings',
    })
  })

  it('nav marks the current section', async () => {
    renderAt('/wallet/notices')
    const nav = await screen.findByRole('navigation', { name: 'Wallet sections' })
    expect(within(nav).getByRole('link', { name: 'Notices' })).toHaveAttribute(
      'aria-current',
      'page',
    )
    expect(within(nav).getByRole('link', { name: 'Overview' })).not.toHaveAttribute('aria-current')
  })

  it('a deep link opens that section', async () => {
    renderAt('/wallet/merchants')
    expect(await screen.findByText('Example API')).toBeInTheDocument()
    expect(screen.getByRole('heading', { level: 1, name: 'Agent Wallet' })).toBeInTheDocument()
    expect(screen.queryByText('Balance and spend')).toBeNull()
  })
})

describe('WalletPage overview', () => {
  it('shows balance, spend, address with explorer link and status', async () => {
    renderAt(PAGE)
    expect(await screen.findByText('$125.50')).toBeInTheDocument()
    expect(screen.getByText('$2.25')).toBeInTheDocument()
    expect(screen.getByText('$1.25')).toBeInTheDocument()
    expect(screen.getByText('$40.00')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'View on Basescan' })).toHaveAttribute(
      'href',
      `https://sepolia.basescan.org/address/${ADDRESS}`,
    )
    expect(screen.getByText(ADDRESS)).toBeInTheDocument()
    expect(screen.getByText('active')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Copy address' })).toBeInTheDocument()
  })

  it('shows the balance as unknown when the chain cannot be read', async () => {
    renderAt(PAGE, {
      'GET /api/v1/wallet/overview': () =>
        json({
          ...OVERVIEW,
          chain: { balance_usd: null, error: 'chain_unavailable', observed_at: null },
        }),
    })
    expect(await screen.findByText('Unknown (chain unavailable)')).toBeInTheDocument()
  })

  it('links mainnet Base addresses to basescan.org', async () => {
    renderAt(PAGE, { 'GET /api/v1/wallet/overview': () => json({ ...OVERVIEW, network: 'base' }) })
    expect(await screen.findByRole('link', { name: 'View on Basescan' })).toHaveAttribute(
      'href',
      `https://basescan.org/address/${ADDRESS}`,
    )
  })

  it('explains an instance with no wallet', async () => {
    renderAt(PAGE, {
      'GET /api/v1/wallet/overview': () =>
        json({ detail: { code: 'wallet_not_provisioned' } }, 404),
    })
    expect(
      await screen.findByText('No Agent Wallet is provisioned on this instance.'),
    ).toBeInTheDocument()
  })

  it('shows a halted banner and resumes the scan', async () => {
    let halted = true
    renderAt(PAGE, {
      'GET /api/v1/wallet/overview': () => json(halted ? OVERVIEW_HALTED : OVERVIEW),
      'POST /api/v1/wallet/resume-scan': () => {
        halted = false
        return json({
          ...FREEZE_RESULT,
          before: { ...WALLET_STATE, scan_halted_reason: 'rpc_mismatch' },
          after: WALLET_STATE,
        })
      },
    })
    expect(await screen.findByRole('region', { name: 'Reconciliation halted' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Resume reconciliation' }))
    await waitFor(() =>
      expect(screen.queryByRole('region', { name: 'Reconciliation halted' })).toBeNull(),
    )
    expect(await bodyOf('POST', '/api/v1/wallet/resume-scan')).toEqual({})
  })

  it('reads a resume-scan refusal readably', async () => {
    renderAt(PAGE, {
      'GET /api/v1/wallet/overview': () => json(OVERVIEW_HALTED),
      'POST /api/v1/wallet/resume-scan': () => json({ detail: { code: 'scan_not_halted' } }, 409),
    })
    fireEvent.click(await screen.findByRole('button', { name: 'Resume reconciliation' }))
    expect(
      await screen.findByText('Reconciliation is not halted (scan_not_halted)'),
    ).toBeInTheDocument()
  })
})
