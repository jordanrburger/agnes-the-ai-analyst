import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, it, vi } from 'vitest'
import { artifactDetailApi, type DataPanel } from './api'
import { createApiClient } from '../../api/client'
import { DataSection } from './DataSection'

const PANEL: DataPanel = {
  settings: {
    data_mode: 'none',
    refresh_min_interval_s: 3600,
    remote_allowed: false,
    public_snapshot_allowed: false,
    share_generation: 1,
    certified_locks: [
      {
        query_name: 'big',
        certified_query_slug: 'big_values',
        certification_id: 'c1',
        certified_at: '2026-11-01T00:00:00+00:00',
        locked_at: '2026-11-02T00:00:00+00:00',
        behind: true,
        revoked: true,
        in_use: true,
      },
    ],
  },
  backing_accounts: [],
  other_service_accounts: 0,
  remote_tables_available: false,
  viewer_authors: { approved: true, group: 'Artifact authors' },
  cadence_choices: [{ seconds: 3600, label: 'Hourly' }],
}

it('lists and unlocks a stored lock while the data status cannot be read', async () => {
  const saveDataSettings = vi.fn().mockResolvedValue({})
  const client = {
    ...artifactDetailApi(createApiClient('csrf-test', 'http://localhost')),
    data: vi.fn().mockRejectedValue(new Error('down')),
    saveDataSettings,
  }
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <DataSection client={client} artifactId="a1" panel={PANEL} pageAdmin={false} />
    </QueryClientProvider>,
  )
  expect(screen.getByText('Locked to an earlier version')).toBeInTheDocument()
  expect(
    screen.getByText('The locked version was revoked, numbers are hidden; unlock to follow.'),
  ).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Unlock version' }))
  const dialog = await screen.findByRole('dialog')
  expect(dialog).toHaveTextContent('Agnes cannot lock back to an earlier version')
  const confirm = screen.getAllByRole('button', { name: 'Unlock version' }).at(-1)
  if (confirm) await userEvent.click(confirm)
  expect(saveDataSettings).toHaveBeenCalledWith('a1', { certified_locks: { big: false } })
})
