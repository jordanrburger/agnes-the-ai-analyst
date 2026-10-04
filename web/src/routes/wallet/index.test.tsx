import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import {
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
      Access: '/wallet/access',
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
  const metric = (name: string) => screen.findByRole('region', { name })

  it('labels every metric with its definition', async () => {
    renderAt(PAGE)
    for (const label of [
      'Chain balance',
      'Available to spend',
      'Pending Purchases',
      'Signed, not settled',
      'Settled today',
      'Settled this month',
      'Wallet Reconciliation',
    ]) {
      expect(await screen.findByRole('button', { name: label })).toHaveAttribute(
        'aria-expanded',
        'false',
      )
    }
    fireEvent.click(screen.getByRole('button', { name: 'Pending Purchases' }))
    expect(
      screen.getByText(/Purchases reserved or signed but neither settled nor released/),
    ).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'More about this figure' })).toHaveAttribute(
      'href',
      '/documentation/agent-wallet#pending-purchases',
    )
  })

  it('shows every figure with its time basis', async () => {
    renderAt(PAGE)
    const balance = await metric('Chain balance')
    expect(within(balance).getByText('$125.50')).toBeInTheDocument()
    expect(
      within(balance).getByText('Read from the chain 2026-10-04 10:00:00 UTC'),
    ).toBeInTheDocument()
    const available = await metric('Available to spend')
    expect(within(available).getByText('$120.25')).toBeInTheDocument()
    expect(
      within(available).getByText('From the ledger, as of 2026-10-04 10:00:00 UTC'),
    ).toBeInTheDocument()
    const today = await metric('Settled today')
    expect(within(today).getByText('$1.25')).toBeInTheDocument()
    expect(within(today).getByText('By purchase date, UTC')).toBeInTheDocument()
    const month = await metric('Settled this month')
    expect(within(month).getByText('$40.00')).toBeInTheDocument()
  })

  it('pending shows signed as a subset not a sum', async () => {
    renderAt(PAGE)
    const pending = await metric('Pending Purchases')
    expect(within(pending).getByText('$2.25')).toBeInTheDocument()
    expect(within(pending).getByText('3 purchases')).toBeInTheDocument()
    const signed = within(pending).getByRole('group', { name: 'Signed, not settled' })
    expect(within(signed).getByText(/^of which/)).toBeInTheDocument()
    expect(within(signed).getByText('$1.50')).toBeInTheDocument()
    expect(within(signed).getByText('2 purchases')).toBeInTheDocument()
    expect(screen.queryByText('$3.75')).toBeNull()
  })

  it('shows the balance as unknown and keeps ledger-based available', async () => {
    renderAt(PAGE, {
      'GET /api/v1/wallet/overview': () =>
        json({
          ...OVERVIEW,
          chain: { balance_usd: null, error: 'chain_unavailable', observed_at: null },
        }),
    })
    const balance = await metric('Chain balance')
    expect(within(balance).getByText('Unknown (chain unavailable)')).toBeInTheDocument()
    expect(within(balance).queryByText('$0')).toBeNull()
    const available = await metric('Available to spend')
    expect(within(available).getByText('$120.25')).toBeInTheDocument()
  })

  it('available is unknown without a ledger', async () => {
    renderAt(PAGE, {
      'GET /api/v1/wallet/overview': () =>
        json({
          ...OVERVIEW,
          current: {
            ...OVERVIEW.current,
            ledger_balance_usd: null,
            ledger_unknown_reason: 'no_journal_entries',
            available_usd: null,
          },
        }),
    })
    const available = await metric('Available to spend')
    expect(within(available).getByText('Unknown (no ledger entries yet)')).toBeInTheDocument()
    expect(within(available).queryByText(/\$0/)).toBeNull()
  })

  it('shows reconciliation status before the block', async () => {
    renderAt(PAGE, {
      'GET /api/v1/wallet/overview': () => json(OVERVIEW_HALTED),
    })
    const recon = await metric('Wallet Reconciliation')
    expect(within(recon).getByText('Halted')).toBeInTheDocument()
    expect(within(recon).getByText('Reason: RPC mismatch')).toBeInTheDocument()
    expect(within(recon).getByText('Last checked 2026-10-04 09:00:00 UTC')).toBeInTheDocument()
    const technical = within(recon).getByText('Technical details')
    expect(technical.closest('details')).not.toHaveAttribute('open')
    expect(within(recon).getByText('Scanned up to block 123400')).toBeInTheDocument()
  })

  it('metrics drill into filtered purchases', async () => {
    renderAt(PAGE)
    expect(await screen.findByRole('link', { name: 'View pending purchases' })).toHaveAttribute(
      'href',
      '/wallet/purchases?state=reserved&state=signed',
    )
    expect(screen.getByRole('link', { name: 'View signed purchases' })).toHaveAttribute(
      'href',
      '/wallet/purchases?state=signed',
    )
    expect(screen.getByRole('link', { name: "View today's settled purchases" })).toHaveAttribute(
      'href',
      '/wallet/purchases?state=settled&since=2026-10-04',
    )
    expect(
      screen.getByRole('link', { name: "View this month's settled purchases" }),
    ).toHaveAttribute('href', '/wallet/purchases?state=settled&since=2026-10-01')
    expect(screen.getByRole('link', { name: 'Explain the balance' })).toHaveAttribute(
      'href',
      '/wallet/reconciliation',
    )
    expect(screen.getByRole('link', { name: 'Open reconciliation' })).toHaveAttribute(
      'href',
      '/wallet/reconciliation',
    )
  })

  it('places funding guidance on the overview', async () => {
    renderAt(PAGE)
    const funding = await screen.findByRole('region', { name: 'Fund the wallet' })
    expect(within(funding).getByText('Send USDC on Base Sepolia')).toBeInTheDocument()
    expect(within(funding).getByRole('button', { name: 'Copy address' })).toBeInTheDocument()
  })

  it('no wallet explains provisioning', async () => {
    renderAt(PAGE, {
      'GET /api/v1/wallet/overview': () =>
        json({ detail: { code: 'wallet_not_provisioned' } }, 404),
    })
    expect(
      await screen.findByText('No Agent Wallet is provisioned on this instance.'),
    ).toBeInTheDocument()
    expect(screen.getByText(/agnes admin wallet key generate/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'How to set up the Agent Wallet' })).toHaveAttribute(
      'href',
      '/documentation/agent-wallet#for-finance-and-admins',
    )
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
