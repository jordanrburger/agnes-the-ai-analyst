import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { ApiClient } from '../../api/client'
import { canRollBackTo, DeploymentsSection, liveDeploymentId } from './deployments'
import { DataAppDetailTestProviders } from './testProviders'
import type { DataAppDeployment, DataAppDetail } from './types'

function deployment(over: Partial<DataAppDeployment>): DataAppDeployment {
  return {
    id: 'd1',
    sha: 'aaaaaaaaaaaa',
    mode: 'prod',
    state: 'succeeded',
    approval_state: 'draft',
    trigger: 'manual',
    triggered_by: 'roman@example.com',
    started_at: '2026-11-25T10:00:00Z',
    finished_at: '2026-11-25T10:02:00Z',
    note: '',
    error: '',
    ref: 'main',
    ...over,
  }
}

const LIVE = deployment({ id: 'live', sha: 'cccccccccccc' })
const EARLIER = deployment({
  id: 'earlier',
  sha: 'bbbbbbbbbbbb',
  state: 'superseded',
  note: 'Close numbers were wrong here',
})
const APPROVED = deployment({
  id: 'approved',
  sha: 'eeeeeeeeeeee',
  state: 'superseded',
  approval_state: 'final',
  started_at: '2026-11-23T10:00:00Z',
})
const FAILED = deployment({ id: 'failed', sha: 'dddddddddddd', state: 'failed' })

const APP = {
  slug: 'cfo-daily-os',
  name: 'CFO Daily OS',
  is_draft: false,
  repo_mode: 'managed',
  deployed_sha: LIVE.sha,
} as DataAppDetail

const reply = (data: unknown) =>
  Promise.resolve({ data, response: { ok: true, status: 200 } as Response })

const refuse = (detail: string) =>
  Promise.resolve({ error: { detail }, response: { ok: false, status: 409 } as Response })

function fakeApi(rollbackFails = false, revokeFails = false) {
  const posted: string[] = []
  const api = {
    GET: vi.fn(() => reply({ count: 3, deployments: [LIVE, EARLIER, FAILED, APPROVED] })),
    POST: vi.fn((path: string) => {
      posted.push(path)
      if (rollbackFails && path.endsWith('/rollback')) return refuse('rollback_sha_unavailable')
      if (revokeFails && path.endsWith('/unapprove')) return refuse('unapprove_target_not_approved')
      return reply({})
    }),
  } as unknown as ApiClient
  return { api, posted }
}

function renderSection(api: ApiClient) {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <DataAppDetailTestProviders>
        <DeploymentsSection api={api} app={APP} />
      </DataAppDetailTestProviders>
    </QueryClientProvider>,
  )
}

describe('rollback targets', () => {
  const ROWS = [LIVE, EARLIER, FAILED, APPROVED]

  it('finds the live version from the deployed commit', () => {
    expect(liveDeploymentId([LIVE, EARLIER], LIVE.sha)).toBe('live')
    expect(liveDeploymentId([LIVE, EARLIER], null)).toBeNull()
  })

  it('offers any earlier deployed version, approved or not, but not the live one', () => {
    expect(canRollBackTo(EARLIER, APP, ROWS)).toBe(true)
    expect(canRollBackTo(LIVE, APP, ROWS)).toBe(false)
    expect(canRollBackTo(FAILED, APP, ROWS)).toBe(false)
    expect(canRollBackTo(EARLIER, { ...APP, is_draft: true }, ROWS)).toBe(false)
    expect(canRollBackTo(EARLIER, { ...APP, repo_mode: 'external' }, ROWS)).toBe(false)
  })

  it('keeps a retry when the rollback to a version failed to start', () => {
    const retry = deployment({ id: 'retry', sha: EARLIER.sha, state: 'failed' })
    const rows = [retry, LIVE, EARLIER]
    const app = { ...APP, deployed_sha: EARLIER.sha }
    expect(liveDeploymentId(rows, EARLIER.sha)).toBeNull()
    expect(canRollBackTo(EARLIER, app, rows)).toBe(true)
    expect(canRollBackTo(LIVE, app, rows)).toBe(true)
  })
})

describe('DeploymentsSection', () => {
  it('marks the live version and offers Roll back only on the earlier one', async () => {
    renderSection(fakeApi().api)
    expect(await screen.findByText('Live · Not approved')).toBeTruthy()
    const buttons = screen.getAllByRole('button', { name: /^Roll back to/ })
    expect(buttons.map((b) => b.getAttribute('aria-label'))).toEqual([
      'Roll back to bbbbbbb',
      'Roll back to eeeeeee',
    ])
  })

  it('approves an unapproved version and rolls back in one confirm, showing its note', async () => {
    const { api, posted } = fakeApi()
    renderSection(api)
    await userEvent.click(await screen.findByRole('button', { name: 'Roll back to bbbbbbb' }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText(/Close numbers were wrong here/)).toBeTruthy()
    await userEvent.click(
      within(dialog).getByRole('button', { name: 'Approve and roll back anyway' }),
    )
    await waitFor(() => expect(posted).toHaveLength(2))
    expect(posted).toEqual([
      '/api/data-apps/{slug}/deployments/{deployment_id}/approve',
      '/api/data-apps/{slug}/deployments/{deployment_id}/rollback',
    ])
  })

  it('takes the approval back when the rollback itself fails', async () => {
    const { api, posted } = fakeApi(true)
    renderSection(api)
    await userEvent.click(await screen.findByRole('button', { name: 'Roll back to bbbbbbb' }))
    const dialog = await screen.findByRole('dialog')
    await userEvent.click(
      within(dialog).getByRole('button', { name: 'Approve and roll back anyway' }),
    )
    await waitFor(() => expect(posted).toHaveLength(3))
    expect(posted[2]).toBe('/api/data-apps/{slug}/deployments/{deployment_id}/unapprove')
    expect(await within(dialog).findByText(/no longer in the app repository/)).toBeTruthy()
  })

  it('says the version stayed approved when taking the approval back also fails', async () => {
    const { api, posted } = fakeApi(true, true)
    renderSection(api)
    await userEvent.click(await screen.findByRole('button', { name: 'Roll back to bbbbbbb' }))
    const dialog = await screen.findByRole('dialog')
    await userEvent.click(
      within(dialog).getByRole('button', { name: 'Approve and roll back anyway' }),
    )
    await waitFor(() => expect(posted).toHaveLength(3))
    expect(await within(dialog).findByText(/still approved/)).toBeTruthy()
  })

  it('points a flagged version at the newest approved one instead', async () => {
    const { api, posted } = fakeApi()
    renderSection(api)
    await userEvent.click(await screen.findByRole('button', { name: 'Roll back to bbbbbbb' }))
    const dialog = await screen.findByRole('dialog')
    await userEvent.click(
      within(dialog).getByRole('button', { name: 'Roll back to eeeeeee instead' }),
    )
    expect(await screen.findByText('Roll back to eeeeeee?')).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: 'Roll back' }))
    await waitFor(() =>
      expect(posted).toEqual(['/api/data-apps/{slug}/deployments/{deployment_id}/rollback']),
    )
  })
})
