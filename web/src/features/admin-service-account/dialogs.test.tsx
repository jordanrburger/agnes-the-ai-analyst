import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { CreateServiceAccountDialog, MintTokenDialog } from './dialogs'

const ACCOUNT = {
  id: 'sa1',
  name: 'Group sync',
  email: 'group-sync@service.local',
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

describe('MintTokenDialog for SharePoint site registration', () => {
  function siteDialog(connections: { id: string; name: string }[]) {
    const onSubmit = vi.fn()
    render(
      <MintTokenDialog
        account={ACCOUNT}
        busy={false}
        error={null}
        minted={null}
        accountsV2
        siteRegistration={{ connections, failed: false, retry: () => {} }}
        onCancel={() => {}}
        onSubmit={onSubmit}
      />,
    )
    return onSubmit
  }

  async function pickSiteKind() {
    await userEvent.click(await screen.findByLabelText('Kind'))
    await userEvent.click(
      await screen.findByRole('option', { name: /SharePoint site registration/ }),
    )
  }

  it('mints for the connection that names the account', async () => {
    const onSubmit = siteDialog([{ id: 'sp1', name: 'Client SharePoint' }])
    await pickSiteKind()
    expect(screen.queryByLabelText('Token name')).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Mint token' }))
    expect(onSubmit).not.toHaveBeenCalled()
    await userEvent.click(screen.getByLabelText('SharePoint connection'))
    await userEvent.click(await screen.findByRole('option', { name: 'Client SharePoint' }))
    await userEvent.click(screen.getByRole('button', { name: 'Mint token' }))
    expect(onSubmit).toHaveBeenLastCalledWith({
      kind: 'sharepoint_sites',
      connectionId: 'sp1',
      expiresInDays: null,
    })
  })

  it('says how to name the account when no connection does', async () => {
    const onSubmit = siteDialog([])
    await pickSiteKind()
    expect(screen.queryByLabelText('SharePoint connection')).not.toBeInTheDocument()
    expect(screen.queryByLabelText('Expires after')).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Mint token' }))
    expect(onSubmit).not.toHaveBeenCalled()
  })
})

describe('MintTokenDialog for a directory import', () => {
  function directoryDialog(sources: string[]) {
    const onSubmit = vi.fn()
    render(
      <MintTokenDialog
        account={ACCOUNT}
        busy={false}
        error={null}
        minted={null}
        accountsV2
        directorySources={{ sources, failed: false }}
        onCancel={() => {}}
        onSubmit={onSubmit}
      />,
    )
    return onSubmit
  }

  async function pickDirectoryKind() {
    await userEvent.type(await screen.findByLabelText('Token name'), 'nightly brain')
    await userEvent.click(screen.getByLabelText('Kind'))
    await userEvent.click(await screen.findByRole('option', { name: 'Directory import' }))
  }

  it('mints for an imported source or a new one, never a reserved name', async () => {
    const onSubmit = directoryDialog(['hr', 'brain'])
    await pickDirectoryKind()
    await userEvent.click(screen.getByRole('button', { name: 'Mint token' }))
    expect(onSubmit).not.toHaveBeenCalled()
    await userEvent.click(screen.getByLabelText('Directory source'))
    await userEvent.click(await screen.findByRole('option', { name: 'brain' }))
    await userEvent.click(screen.getByRole('button', { name: 'Mint token' }))
    expect(onSubmit).toHaveBeenLastCalledWith({
      kind: 'directory_import',
      name: 'nightly brain',
      source: 'brain',
      expiresInDays: null,
    })
    await userEvent.clear(screen.getByLabelText('Directory source'))
    await userEvent.type(screen.getByLabelText('Directory source'), 'admin')
    await userEvent.click(await screen.findByRole('option', { name: /New source/ }))
    await userEvent.click(screen.getByRole('button', { name: 'Mint token' }))
    expect(onSubmit).toHaveBeenCalledTimes(1)
    expect(screen.getByText(/keeps “admin”/)).toBeInTheDocument()
    await userEvent.clear(screen.getByLabelText('Directory source'))
    await userEvent.type(screen.getByLabelText('Directory source'), 'okta')
    await userEvent.click(await screen.findByRole('option', { name: /New source “okta”/ }))
    await userEvent.click(screen.getByRole('button', { name: 'Mint token' }))
    expect(onSubmit).toHaveBeenLastCalledWith({
      kind: 'directory_import',
      name: 'nightly brain',
      source: 'okta',
      expiresInDays: null,
    })
  })

  it('is not offered while service accounts v2 is off', async () => {
    const onSubmit = vi.fn()
    render(
      <MintTokenDialog
        account={ACCOUNT}
        busy={false}
        error={null}
        minted={null}
        accountsV2={false}
        directorySources={{ sources: ['hr'], failed: false }}
        onCancel={() => {}}
        onSubmit={onSubmit}
      />,
    )
    await userEvent.click(await screen.findByLabelText('Kind'))
    await screen.findByRole('option', { name: /Session telemetry/ })
    expect(screen.queryByRole('option', { name: 'Directory import' })).not.toBeInTheDocument()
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
