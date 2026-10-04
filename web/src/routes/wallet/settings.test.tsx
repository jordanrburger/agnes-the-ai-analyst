import { fireEvent, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { ADDRESS } from '../../features/wallet/testing/fixtures'
import { json, renderAt, requests, stubFetch } from '../../features/wallet/testing/harness'

stubFetch()

const PAGE = '/wallet/settings'

describe('WalletPage settings', () => {
  it('freezes the wallet after a confirmation', async () => {
    renderAt(PAGE, {
      'POST /api/v1/wallet/freeze': () =>
        json({ id: 'w1', address: ADDRESS, network: 'base-sepolia', status: 'frozen' }),
    })
    fireEvent.click(await screen.findByRole('button', { name: 'Freeze wallet' }))
    const dialog = screen.getByRole('dialog')
    expect(within(dialog).getByText(/every new Wallet Purchase is refused/)).toBeInTheDocument()
    fireEvent.click(within(dialog).getByRole('button', { name: 'Freeze' }))
    await screen.findByText('Wallet frozen')
    expect(requests.some((r) => r.method === 'POST' && r.url.endsWith('/freeze'))).toBe(true)
  })

  it('shows a freeze refusal readably', async () => {
    renderAt(PAGE, {
      'POST /api/v1/wallet/freeze': () => json({ detail: { code: 'wallet_not_active' } }, 409),
    })
    fireEvent.click(await screen.findByRole('button', { name: 'Freeze wallet' }))
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Freeze' }))
    expect(
      await screen.findByText('The wallet is not active (wallet_not_active)'),
    ).toBeInTheDocument()
  })
})
