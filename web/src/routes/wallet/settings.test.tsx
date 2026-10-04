import { fireEvent, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { FREEZE_RESULT, OVERVIEW_FROZEN } from '../../features/wallet/testing/fixtures'
import { bodyOf, json, renderAt, stubFetch } from '../../features/wallet/testing/harness'

stubFetch()

const PAGE = '/wallet/settings'

describe('WalletPage settings', () => {
  it('freezes the wallet with a reason', async () => {
    renderAt(PAGE, { 'POST /api/v1/wallet/freeze': () => json(FREEZE_RESULT) })
    fireEvent.click(await screen.findByRole('button', { name: 'Freeze wallet' }))
    const dialog = within(screen.getByRole('dialog'))
    expect(dialog.getByText('Every new purchase by every agent is refused.')).toBeInTheDocument()
    fireEvent.change(dialog.getByLabelText('Reason (required)'), {
      target: { value: 'Incident' },
    })
    fireEvent.click(dialog.getByRole('button', { name: 'Freeze wallet' }))
    expect(await screen.findByRole('dialog', { name: 'Wallet frozen' })).toBeInTheDocument()
    expect(await bodyOf('POST', '/api/v1/wallet/freeze')).toEqual({ reason: 'Incident' })
  })

  it('shows who froze the wallet, when and why', async () => {
    renderAt(PAGE, { 'GET /api/v1/wallet/overview': () => json(OVERVIEW_FROZEN) })
    await screen.findByRole('heading', { name: 'Freeze the wallet' })
    const security = within(document.getElementById('security') as HTMLElement)
    expect(security.getByText('Ada Lovelace')).toBeInTheDocument()
    expect(security.getByText('2026-10-03 09:00:00 UTC')).toBeInTheDocument()
    expect(security.getByText('Unknown merchant charged twice')).toBeInTheDocument()
  })
})
