import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { clickToastAction, toastShown } from '../../test-toasts'
import {
  currentApi,
  json,
  Providers,
  stubApi,
  type Call,
} from '../notifications/panels/testSupport'
import { artifactDetailApi } from './api'
import { ShareRequests, UNDO_MS } from './ShareRequests'

const REQUEST = {
  id: 'r1',
  artifact_id: 'a1',
  created_at: '2026-11-12T10:00:00Z',
  message: 'Need it for the close',
  requester: { id: 'u1', name: 'Ana Novak', email: 'ana@example.com' },
  status: 'pending',
}

let open = true
let dataOutcome: unknown = null
let decision: () => Response
let calls: Call[]

function setup(quickShare = true) {
  open = true
  decision = () =>
    json({ ...REQUEST, status: 'approved', granted_level: 'read', decided_at: REQUEST.created_at })
  calls = stubApi({
    'GET /api/artifacts/access-requests': () =>
      json({ items: open ? [{ ...REQUEST, data_outcome: dataOutcome }] : [] }),
    'GET /api/artifacts/a1/page-context': () => json({ quick_share_enabled: quickShare }),
    'POST /api/artifacts/access-requests/r1/decision': () => {
      const response = decision()
      if (response.ok) open = false
      return response
    },
  })
  return render(
    <Providers>
      <ShareRequests client={artifactDetailApi(currentApi())} artifactId="a1" />
    </Providers>,
  )
}

const decisions = () => calls.filter((c) => c.method === 'POST')
const listReads = () =>
  calls.filter((c) => c.method === 'GET' && c.path === '/api/artifacts/access-requests').length

async function pass(ms: number) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms)
  })
}

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
})

afterEach(() => {
  dataOutcome = null
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

describe('ShareRequests', () => {
  it('keeps a shared person as a quiet pending row and saves when the toast closes', async () => {
    setup()
    decision = () => json({ ...REQUEST, status: 'approved', granted_level: 'manage' })
    await userEvent.click(await screen.findByRole('combobox', { name: 'Role for Ana Novak' }))
    await userEvent.click(await screen.findByRole('option', { name: 'Editor' }))
    fireEvent.click(await screen.findByRole('button', { name: "Approve Ana Novak's request" }))
    expect(screen.getByText('Editor · Approving…')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: "Approve Ana Novak's request" })).toBeNull()
    expect(
      screen.getByRole('button', { name: "Undo approving Ana Novak's request" }),
    ).toBeInTheDocument()
    await toastShown('Approving Ana Novak…')
    await pass(UNDO_MS - 1000)
    expect(decisions()).toHaveLength(0)
    await pass(2000)
    await waitFor(() => expect(decisions()).toHaveLength(1))
    expect(decisions()[0]?.body).toEqual({ decision: 'approve', level: 'manage' })
    await toastShown(/Ana Novak.*Editor/, 'success')
    await waitFor(() => expect(screen.queryByText('Ana Novak')).toBeNull())
  })

  it('disables Approve with the reason when the requester needs data approval', async () => {
    dataOutcome = {
      data: 'needs_data_approval',
      reason: 'not_covered',
      approvable: false,
      blockers: [],
    }
    setup()
    const approve = await screen.findByRole('button', { name: "Approve Ana Novak's request" })
    expect(approve).toHaveAttribute('aria-disabled', 'true')
    fireEvent.click(approve)
    expect(screen.queryByText(/Approving…/)).toBeNull()
    expect(screen.getByText(/Needs data approval/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: "Decline Ana Novak's request" })).not.toHaveAttribute(
      'aria-disabled',
      'true',
    )
  })

  it('lets Approve through with a warning when the data is blocked for everyone', async () => {
    dataOutcome = {
      data: 'blocked',
      reason: 'artifact_blocked',
      approvable: true,
      blockers: [{ kind: 'group', id: 'g1', name: 'Operations' }],
    }
    setup()
    expect(
      await screen.findByText(/Approving opens the artifact without the data/),
    ).toBeInTheDocument()
    expect(screen.getByRole('button', { name: "Approve Ana Novak's request" })).not.toHaveAttribute(
      'aria-disabled',
      'true',
    )
  })

  it('declines with no role and says so', async () => {
    setup()
    fireEvent.click(await screen.findByRole('button', { name: "Decline Ana Novak's request" }))
    expect(screen.getByText('Declining…')).toBeInTheDocument()
    await toastShown("Declining Ana Novak's request…")
    await pass(UNDO_MS + 1000)
    await waitFor(() => expect(decisions()).toHaveLength(1))
    expect(decisions()[0]?.body).toEqual({ decision: 'decline' })
    await toastShown("Declined Ana Novak's request", 'success')
  })

  it('Undo brings the request back and sends nothing', async () => {
    setup()
    fireEvent.click(await screen.findByRole('button', { name: "Approve Ana Novak's request" }))
    await toastShown('Approving Ana Novak…')
    act(() => clickToastAction('Approving Ana Novak…', 'Undo'))
    expect(
      await screen.findByRole('button', { name: "Approve Ana Novak's request" }),
    ).toBeInTheDocument()
    await pass(UNDO_MS * 2)
    expect(decisions()).toHaveLength(0)
  })

  it('saves at once when the dialog closes during the Undo window', async () => {
    const view = setup()
    fireEvent.click(await screen.findByRole('button', { name: "Approve Ana Novak's request" }))
    view.unmount()
    await waitFor(() => expect(decisions()).toHaveLength(1))
  })

  it('puts the request back and reloads the list when saving fails', async () => {
    setup()
    decision = () =>
      json(
        {
          detail: {
            error: 'audience_exceeded',
            message: 'The live-data account does not cover Ana.',
            hint: 'Ask an admin to widen its audience.',
          },
        },
        409,
      )
    fireEvent.click(await screen.findByRole('button', { name: "Approve Ana Novak's request" }))
    const before = listReads()
    await pass(UNDO_MS + 1000)
    await toastShown(/Ask an admin to widen its audience/, 'error')
    expect(
      await screen.findByRole('button', { name: "Approve Ana Novak's request" }),
    ).toBeInTheDocument()
    await waitFor(() => expect(listReads()).toBeGreaterThan(before))
  })

  it('removes a request that closed while the Share dialog was open', async () => {
    setup()
    decision = () => {
      open = false
      return json(
        { detail: { error: 'request_closed', message: 'this request was already answered' } },
        409,
      )
    }
    fireEvent.click(await screen.findByRole('button', { name: "Approve Ana Novak's request" }))
    const before = listReads()
    await pass(UNDO_MS + 1000)
    await waitFor(() => expect(listReads()).toBeGreaterThan(before))
    expect(screen.queryByRole('button', { name: "Approve Ana Novak's request" })).toBeNull()
    expect(decisions()).toHaveLength(1)
  })

  it('does not claim a share when the person already had access', async () => {
    setup()
    decision = () => json({ ...REQUEST, status: 'resolved', granted_level: null })
    fireEvent.click(await screen.findByRole('button', { name: "Approve Ana Novak's request" }))
    await pass(UNDO_MS + 1000)
    await toastShown('Ana Novak already had access, so nothing was changed', 'success')
  })

  it('hides the role and sends no level while quick share is off', async () => {
    setup(false)
    fireEvent.click(await screen.findByRole('button', { name: "Approve Ana Novak's request" }))
    expect(screen.queryByRole('combobox', { name: 'Role for Ana Novak' })).toBeNull()
    await pass(UNDO_MS + 1000)
    await waitFor(() => expect(decisions()).toHaveLength(1))
    expect(decisions()[0]?.body).toEqual({ decision: 'approve' })
  })
})
