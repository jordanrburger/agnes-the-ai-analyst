import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { CreateServiceAccountDialog, MintTokenDialog } from './dialogs'

const ACCOUNT = {
  id: 'sa1',
  name: 'Power BI sync',
  email: 'power-bi-sync@service.local',
  active: true,
  created_at: '2026-11-01T08:00:00Z',
  token_count: 0,
}

function mintDialog(accountsV2: boolean) {
  const onSubmit = vi.fn()
  render(
    <MintTokenDialog
      account={ACCOUNT}
      busy={false}
      error={null}
      minted={null}
      accountsV2={accountsV2}
      onCancel={() => {}}
      onSubmit={onSubmit}
    />,
  )
  return onSubmit
}

describe('MintTokenDialog', () => {
  it('mints a read-only token unless Only read data is unticked', async () => {
    const onSubmit = mintDialog(true)
    await userEvent.type(await screen.findByLabelText('Token name'), 'nightly')
    await userEvent.type(screen.getByLabelText('Expires after'), '400')
    await userEvent.click(screen.getByRole('button', { name: 'Mint token' }))
    expect(onSubmit).not.toHaveBeenCalled()
    await userEvent.clear(screen.getByLabelText('Expires after'))
    await userEvent.type(screen.getByLabelText('Expires after'), '30')
    await userEvent.click(screen.getByRole('button', { name: 'Mint token' }))
    expect(onSubmit).toHaveBeenLastCalledWith({
      kind: 'general',
      name: 'nightly',
      scopes: ['read:data'],
      expiresInDays: 30,
    })
    await userEvent.click(screen.getByRole('checkbox', { name: /Only read data/ }))
    await userEvent.click(screen.getByRole('button', { name: 'Mint token' }))
    expect(onSubmit).toHaveBeenLastCalledWith({
      kind: 'general',
      name: 'nightly',
      scopes: [],
      expiresInDays: 30,
    })
  })

  it('offers neither token scopes nor an expiry while the switch is off', async () => {
    const onSubmit = mintDialog(false)
    await userEvent.type(await screen.findByLabelText('Token name'), 'nightly')
    expect(screen.queryByRole('checkbox', { name: /Only read data/ })).not.toBeInTheDocument()
    expect(screen.queryByLabelText('Expires after')).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Mint token' }))
    expect(onSubmit).toHaveBeenCalledWith({
      kind: 'general',
      name: 'nightly',
      scopes: [],
      expiresInDays: null,
    })
  })
})

describe('CreateServiceAccountDialog', () => {
  it('creates the account without its own group when the box is unticked', async () => {
    const onSubmit = vi.fn()
    render(
      <CreateServiceAccountDialog
        open
        busy={false}
        error={null}
        accountsV2
        groups={{ data: [], isError: false, refetch: () => {} }}
        onCancel={() => {}}
        onSubmit={onSubmit}
      />,
    )
    await userEvent.type(await screen.findByLabelText('Name'), 'HR sync')
    await userEvent.click(
      screen.getByRole('checkbox', { name: /Create its own group svc:hr-sync/ }),
    )
    await userEvent.click(screen.getByRole('button', { name: 'Create' }))
    expect(onSubmit).toHaveBeenCalledWith({ name: 'HR sync', slug: 'hr-sync', create_group: false })
  })
})
