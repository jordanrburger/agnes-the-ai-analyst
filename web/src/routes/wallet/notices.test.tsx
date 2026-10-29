import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { NOTICE_LIMIT } from '../../features/wallet/api/notices'
import { OVERVIEW_READER } from '../../features/wallet/testing/fixtures'
import { bodyOf, json, renderAt, requests, stubFetch } from '../../features/wallet/testing/harness'

vi.mock('../../features/wallet/api/notices', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../features/wallet/api/notices')>()),
  NOTICE_LIMIT: 5,
}))

stubFetch()

const PAGE = '/wallet/notices'

describe('WalletPage notices', () => {
  it('keeps the order the server sends', async () => {
    renderAt(PAGE)
    await screen.findByText('Newer notice')
    const titles = screen.getAllByText(/(Older|Newer) notice/).map((n) => n.textContent)
    expect(titles).toEqual(['Older notice', 'Newer notice'])
  })

  it('asks the server for the selected kind', async () => {
    renderAt(PAGE)
    await screen.findByText('Newer notice')
    fireEvent.click(screen.getByRole('combobox', { name: 'Notice kind' }))
    fireEvent.click(await screen.findByRole('option', { name: 'Low balance' }))
    await waitFor(() =>
      expect(
        requests.some(
          (r) =>
            new URL(r.url).pathname === '/api/v1/wallet/notices' &&
            new URL(r.url).searchParams.get('kind') === 'wallet.low_balance',
        ),
      ).toBe(true),
    )
  })
})

const PAYEE = '0x1234567890abcdef1234567890abcdef12345678'

const notice = (over: Record<string, unknown>) => ({
  id: 'n9',
  kind: 'wallet.low_balance',
  severity: 'urgent',
  incident_key: 'low_balance:wallet:w1',
  title: 'Agent Wallet balance is low',
  message: 'The Agent Wallet holds 2.00 USD, below 10.00 USD.',
  related: null,
  created_at: '2026-10-02T08:00:00Z',
  delivered_at: null,
  workflow: 'condition',
  resolved_automatically: false,
  ...over,
})

const only = (...notices: Record<string, unknown>[]) => ({
  'GET /api/v1/wallet/notices': () => json({ notices, can_manage_notices: true }),
})

const noticeRequests = () =>
  requests
    .map((r) => new URL(r.url))
    .filter((u) => u.pathname === '/api/v1/wallet/notices')
    .map((u) => u.searchParams)

describe('WalletPage readable notices', () => {
  it('shows readable events not kind tags', async () => {
    renderAt(PAGE, only(notice({})))
    const row = (await screen.findByText('Low balance')).closest('tr')
    expect(row).toBeTruthy()
    const cells = within(row as HTMLElement)
    expect(cells.getByText('The Agent Wallet holds 2.00 USD, below 10.00 USD.')).toBeTruthy()
    expect(cells.getByText(/chain balance fell below the warning threshold/i)).toBeTruthy()
    expect(cells.getByText('Urgent')).toBeTruthy()
    expect(cells.getByText('wallet.low_balance').closest('details')).toBeTruthy()
  })

  it('links the related record', async () => {
    renderAt(
      PAGE,
      only(notice({ related: { type: 'purchase', id: 'p1', href: '/wallet/purchases/p1' } })),
    )
    const link = await screen.findByRole('link', { name: 'Purchase p1' })
    expect(link.getAttribute('href')).toBe('/wallet/purchases/p1')
  })

  it('ignores a related link outside the wallet', async () => {
    renderAt(
      PAGE,
      only(notice({ related: { type: 'purchase', id: 'p1', href: 'https://evil.example/p1' } })),
    )
    expect(await screen.findByText('Purchase p1')).toBeTruthy()
    expect(screen.queryByRole('link', { name: 'Purchase p1' })).toBeNull()
  })

  it('shortens addresses with copy', async () => {
    renderAt(
      PAGE,
      only(
        notice({
          kind: 'merchant.new',
          severity: 'warning',
          title: 'New Merchant paid',
          message: `Agent Scout made the first Wallet Purchase from https://api.example (payee ${PAYEE}).`,
        }),
      ),
    )
    expect(await screen.findByText('0x1234…5678')).toBeTruthy()
    expect(screen.getByText('New merchant paid')).toBeTruthy()
    expect(screen.queryByText(new RegExp(PAYEE))).toBeNull()
    expect(screen.getByRole('button', { name: 'Copy address' })).toBeTruthy()
  })

  it('kind filter lives in the URL', async () => {
    renderAt(`${PAGE}?kind=wallet.topup`)
    await waitFor(() =>
      expect(noticeRequests().some((p) => p.get('kind') === 'wallet.topup')).toBe(true),
    )
    expect(noticeRequests().every((p) => p.get('kind') === 'wallet.topup')).toBe(true)
    expect(screen.getByRole('combobox', { name: 'Notice kind' }).textContent).toContain('Top-up')
  })

  it('the unresolved status filter lives in the URL and reaches the API', async () => {
    renderAt(`${PAGE}?status=unresolved`)
    await waitFor(() =>
      expect(noticeRequests().some((p) => p.get('status') === 'unresolved')).toBe(true),
    )
    expect(screen.getByRole('combobox', { name: 'Notice status' }).textContent).toContain(
      'Unresolved',
    )
  })

  it('drops an unknown kind from the URL', async () => {
    renderAt(`${PAGE}?kind=bogus`)
    await screen.findByText('Newer notice')
    expect(noticeRequests().every((p) => p.get('kind') === null)).toBe(true)
    expect(screen.queryByRole('button', { name: 'Clear filters' })).toBeNull()
  })

  it('clear filters resets the kind', async () => {
    renderAt(`${PAGE}?kind=wallet.topup`)
    fireEvent.click(await screen.findByRole('button', { name: 'Clear filters' }))
    await waitFor(() => expect(noticeRequests().some((p) => p.get('kind') === null)).toBe(true))
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Clear filters' })).toBeNull())
  })

  it('separates live conditions from the notice log', async () => {
    renderAt(PAGE)
    await screen.findByText('Newer notice')
    expect(screen.getByText(/sent is not the same as handled/i)).toBeTruthy()
  })
})

describe('WalletPage notices paging', () => {
  const page = (from: number, count: number) =>
    Array.from({ length: count }, (_, i) => ({
      id: `n${from + i}`,
      kind: 'wallet.topup',
      title: `Notice ${from + i}`,
      message: 'm',
      created_at: new Date(Date.UTC(2026, 9, 2, 8, 0, 0) - i * 1000).toISOString(),
      delivered_at: null,
      workflow: 'condition',
      resolved_automatically: false,
    }))

  it('loads the next older page from the cursor and keeps the kind', async () => {
    renderAt(PAGE, {
      'GET /api/v1/wallet/notices': (r) => {
        const params = new URL(r.url).searchParams
        return json({ notices: params.get('before') ? page(1000, 2) : page(0, NOTICE_LIMIT) })
      },
    })
    await screen.findByText('Notice 0')
    fireEvent.click(screen.getByRole('button', { name: 'Load older' }))
    await screen.findByText('Notice 1000')
    expect(screen.getByText('Notice 0')).toBeTruthy()
    const cursor = requests.map((r) => new URL(r.url).searchParams).find((p) => p.get('before'))
    expect(cursor?.get('before')).toBe('2026-10-02T07:59:56.000Z')
    expect(cursor?.get('before_id')).toBe('n4')
    expect(screen.queryByRole('button', { name: 'Load older' })).toBeNull()
  })

  it('keeps the loaded notices when an older page fails', async () => {
    renderAt(PAGE, {
      'GET /api/v1/wallet/notices': (r) =>
        new URL(r.url).searchParams.get('before')
          ? json({ detail: 'boom' }, 500)
          : json({ notices: page(0, NOTICE_LIMIT), can_manage_notices: true }),
    })
    await screen.findByText('Notice 0')
    fireEvent.click(screen.getByRole('button', { name: 'Load older' }))
    expect(await screen.findByText(/Failed to load older notices/)).toBeTruthy()
    expect(screen.getByText('Notice 0')).toBeTruthy()
  })

  it('offers no older page when the first one is not full', async () => {
    renderAt(PAGE)
    await screen.findByText('Newer notice')
    expect(screen.queryByRole('button', { name: 'Load older' })).toBeNull()
  })
})

const ADA_REF = { id: 'u-ada', name: 'Ada Lovelace', email: 'ada@example.com', deleted: false }

const OPEN = notice({
  status: 'open',
  acknowledged_by: null,
  acknowledged_at: null,
  resolved_by: null,
  resolved_at: null,
  resolution_note: null,
})

const ACKNOWLEDGED = {
  ...OPEN,
  status: 'acknowledged',
  acknowledged_by: ADA_REF,
  acknowledged_at: '2026-10-02T09:00:00Z',
}

const RESOLVED = {
  ...ACKNOWLEDGED,
  status: 'resolved',
  resolved_by: ADA_REF,
  resolved_at: '2026-10-02T10:00:00Z',
  resolution_note: 'Topped up from treasury',
}

describe('WalletPage notice workflow', () => {
  it('shows the workflow of each notice', async () => {
    renderAt(PAGE, only(OPEN))
    expect(await screen.findByText('Workflow: Condition')).toBeInTheDocument()
  })

  it('an activity notice has no acknowledge or resolve', async () => {
    renderAt(PAGE, only({ ...OPEN, workflow: 'activity', kind: 'wallet.topup' }))
    expect(await screen.findByText('Workflow: Activity')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Acknowledge' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Resolve' })).toBeNull()
  })

  it('shows the automatic resolver', async () => {
    renderAt(PAGE, only({ ...RESOLVED, resolved_by: null, resolved_automatically: true }))
    expect(await screen.findByText('Agnes (automatic)')).toBeInTheDocument()
  })

  it('an investigator without control can acknowledge', async () => {
    renderAt(PAGE, {
      ...only(OPEN),
      'GET /api/v1/wallet/overview': () => json({ ...OVERVIEW_READER, can_manage_notices: true }),
    })
    expect(await screen.findByRole('button', { name: 'Acknowledge' })).toBeInTheDocument()
  })

  it('acknowledges an open notice and shows who and when', async () => {
    let current: Record<string, unknown> = OPEN
    renderAt(PAGE, {
      'GET /api/v1/wallet/notices': () => json({ notices: [current], can_manage_notices: true }),
      'PUT /api/v1/wallet/notices/n9/acknowledgement': () => {
        current = ACKNOWLEDGED
        return json({ before: OPEN, after: ACKNOWLEDGED, after_is_current: true })
      },
    })
    fireEvent.click(await screen.findByRole('button', { name: 'Acknowledge' }))
    expect(await screen.findByText('Notice acknowledged.')).toBeInTheDocument()
    expect(await screen.findByText('Acknowledged by')).toBeInTheDocument()
    expect(screen.getByText('Ada Lovelace')).toBeInTheDocument()
    expect(screen.getByText('2026-10-02 09:00:00 UTC')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Acknowledge' })).toBeNull()
  })

  it('resolves a notice with a required note', async () => {
    renderAt(PAGE, {
      ...only(ACKNOWLEDGED),
      'PUT /api/v1/wallet/notices/n9/resolution': () =>
        json({ before: ACKNOWLEDGED, after: RESOLVED, after_is_current: true }),
    })
    fireEvent.click(await screen.findByRole('button', { name: 'Resolve' }))
    const dialog = within(screen.getByRole('dialog', { name: 'Resolve notice' }))
    const submit = dialog.getByRole('button', { name: 'Resolve notice' })
    expect(submit).toBeDisabled()
    fireEvent.change(dialog.getByLabelText('What was done (required)'), {
      target: { value: 'Topped up from treasury' },
    })
    fireEvent.click(submit)
    expect(await screen.findByText('Notice resolved.')).toBeInTheDocument()
    expect(await bodyOf('PUT', '/api/v1/wallet/notices/n9/resolution')).toEqual({
      note: 'Topped up from treasury',
    })
  })

  it('shows the resolution note as plain text', async () => {
    renderAt(PAGE, only({ ...RESOLVED, resolution_note: '<b>done</b>' }))
    expect(await screen.findByText('<b>done</b>')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Resolve' })).toBeNull()
  })

  it('a reader sees the status without actions', async () => {
    renderAt(PAGE, {
      ...only(OPEN),
      'GET /api/v1/wallet/overview': () => json(OVERVIEW_READER),
    })
    expect(await screen.findByText('Open')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Acknowledge' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Resolve' })).toBeNull()
  })

  it('reads a refused acknowledgement readably', async () => {
    renderAt(PAGE, {
      ...only(OPEN),
      'PUT /api/v1/wallet/notices/n9/acknowledgement': () =>
        json({ detail: { code: 'notice_already_acknowledged' } }, 409),
    })
    fireEvent.click(await screen.findByRole('button', { name: 'Acknowledge' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('notice_already_acknowledged')
  })
})
