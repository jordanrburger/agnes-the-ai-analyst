import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../api/client'
import type { Bootstrap } from '../bootstrap'
import { createAppRouter } from '../router'

const PAGE = '/wallet'

type Handler = (req: Request) => Response | Promise<Response>
const handlers = new Map<string, Handler>()
const requests: Request[] = []

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

beforeEach(() => {
  handlers.clear()
  requests.length = 0
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    requests.push(req.clone())
    const url = new URL(req.url)
    const handler = handlers.get(`${req.method} ${url.pathname}`)
    if (!handler) return json({ detail: `unhandled ${req.method} ${url.pathname}` }, 500)
    return handler(req)
  })
})
afterEach(() => vi.unstubAllGlobals())

const ADDRESS = '0x00000000000000000000000000000000000000a1'
const TX = '0x' + 'b'.repeat(64)

const OVERVIEW = {
  address: ADDRESS,
  network: 'base-sepolia',
  status: 'active',
  balance_usd: '125.50',
  balance_error: null,
  outstanding_usd: '3.00',
  settled_today_usd: '1.25',
  settled_month_usd: '40.00',
  signed_count: 2,
  scan_cursor_block: 123456,
  scan_halted_reason: null,
}

const PURCHASE = {
  id: 'p1',
  reserved_at: '2026-10-02T10:00:00Z',
  funding_user_id: 'user-ada',
  agent_id: 'agent-research',
  session_id: null,
  turn_id: null,
  mandate_id: 'm1',
  merchant_id: 'mer1',
  merchant_origin: 'https://api.example.com',
  url: 'https://api.example.com/report',
  purpose: 'report',
  amount_usd: '0.50',
  state: 'settled',
  refusal: null,
  tx_hash: TX,
  response_status: 200,
  network: 'base',
}

const MERCHANT = {
  id: 'mer1',
  origin: 'https://api.example.com',
  pay_to: '0x00000000000000000000000000000000000000c3',
  network: 'base-sepolia',
  display_name: 'Example API',
  status: 'observed',
  status_reason: null,
  daily_usd: null,
  monthly_usd: null,
  published_max_usd: '1.00',
  first_seen_agent_id: 'agent-research',
  created_at: '2026-10-01T00:00:00Z',
  updated_at: '2026-10-01T00:00:00Z',
}

const ALLOWANCE = {
  user_id: 'user-ada',
  email: 'ada@example.com',
  name: 'Ada Lovelace',
  daily_usd: '5.00',
  monthly_usd: '50.00',
  frozen: false,
  set_by: 'admin-1',
  updated_at: '2026-10-01T00:00:00Z',
}

const NOTICES = {
  notices: [
    {
      id: 'n1',
      kind: 'low_balance',
      title: 'Older notice',
      message: 'Balance dropped.',
      created_at: '2026-10-01T08:00:00Z',
      delivered_at: null,
    },
    {
      id: 'n2',
      kind: 'scan_halted',
      title: 'Newer notice',
      message: 'Reconciliation halted.',
      created_at: '2026-10-02T08:00:00Z',
      delivered_at: '2026-10-02T08:01:00Z',
    },
  ],
}

function mount(overrides: Record<string, Handler> = {}) {
  handlers.set('GET /api/v1/wallet/overview', () => json(OVERVIEW))
  handlers.set('GET /api/v1/wallet/finance/purchases', () => json([PURCHASE]))
  handlers.set('GET /api/v1/wallet/merchants', () => json([MERCHANT]))
  handlers.set('GET /api/v1/wallet/allowances', () => json([ALLOWANCE]))
  handlers.set('GET /api/v1/wallet/notices', () => json(NOTICES))
  for (const [key, handler] of Object.entries(overrides)) handlers.set(key, handler)
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'ada@example.com', name: 'Ada', is_admin: true },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: PAGE,
    routes: [{ path: PAGE, spa: true }],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [PAGE] }))
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

async function openTab(name: string) {
  fireEvent.click(await screen.findByRole('radio', { name }))
}

function rowWith(text: string) {
  const row = screen.getByText(text).closest('tr')
  if (!row) throw new Error(`no row for ${text}`)
  return within(row)
}

async function bodyOf(method: string, path: string) {
  const req = requests.find((r) => r.method === method && new URL(r.url).pathname === path)
  if (!req) throw new Error(`no ${method} ${path}`)
  const text = await req.text()
  return text ? JSON.parse(text) : null
}

describe('WalletPage overview', () => {
  it('shows balance, spend, address with explorer link and status', async () => {
    mount()
    expect(await screen.findByText('$125.50')).toBeInTheDocument()
    expect(screen.getByText('$3.00')).toBeInTheDocument()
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
    mount({
      'GET /api/v1/wallet/overview': () =>
        json({ ...OVERVIEW, balance_usd: null, balance_error: 'chain_unavailable' }),
    })
    expect(await screen.findByText('Unknown (chain unavailable)')).toBeInTheDocument()
  })

  it('links mainnet Base addresses to basescan.org', async () => {
    mount({ 'GET /api/v1/wallet/overview': () => json({ ...OVERVIEW, network: 'base' }) })
    expect(await screen.findByRole('link', { name: 'View on Basescan' })).toHaveAttribute(
      'href',
      `https://basescan.org/address/${ADDRESS}`,
    )
  })

  it('explains an instance with no wallet', async () => {
    mount({
      'GET /api/v1/wallet/overview': () =>
        json({ detail: { code: 'wallet_not_provisioned' } }, 404),
    })
    expect(
      await screen.findByText('No Agent Wallet is provisioned on this instance.'),
    ).toBeInTheDocument()
  })

  it('shows a halted banner and resumes the scan', async () => {
    let halted = true
    mount({
      'GET /api/v1/wallet/overview': () =>
        json({ ...OVERVIEW, scan_halted_reason: halted ? 'cursor_mismatch' : null }),
      'POST /api/v1/wallet/resume-scan': () => {
        halted = false
        return json({ id: 'w1', address: ADDRESS, network: 'base-sepolia', status: 'active' })
      },
    })
    expect(await screen.findByText(/Reconciliation is halted: cursor_mismatch/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Resume scan' }))
    await waitFor(() => expect(screen.queryByText(/Reconciliation is halted/)).toBeNull())
    expect(await bodyOf('POST', '/api/v1/wallet/resume-scan')).toEqual({})
  })

  it('reads a resume-scan refusal readably', async () => {
    mount({
      'GET /api/v1/wallet/overview': () => json({ ...OVERVIEW, scan_halted_reason: 'reorg' }),
      'POST /api/v1/wallet/resume-scan': () => json({ detail: { code: 'scan_not_halted' } }, 409),
    })
    fireEvent.click(await screen.findByRole('button', { name: 'Resume scan' }))
    expect(
      await screen.findByText('Resume failed: Reconciliation is not halted (scan_not_halted)'),
    ).toBeInTheDocument()
  })
})

describe('WalletPage purchases', () => {
  it('lists purchases with a transaction link and filters the CSV download', async () => {
    mount()
    await openTab('Purchases')
    await screen.findByText('agent-research')
    const row = rowWith('agent-research')
    expect(row.getByText('user-ada')).toBeInTheDocument()
    expect(row.getByText('https://api.example.com')).toBeInTheDocument()
    expect(row.getByText('$0.50')).toBeInTheDocument()
    expect(row.getByText('settled')).toBeInTheDocument()
    expect(row.getByText('200')).toBeInTheDocument()
    expect(row.getByRole('link', { name: /0xbbbbbb/ })).toHaveAttribute(
      'href',
      `https://basescan.org/tx/${TX}`,
    )

    fireEvent.change(screen.getByLabelText('User'), { target: { value: 'user-ada' } })
    fireEvent.click(screen.getByRole('button', { name: 'Apply filters' }))
    await waitFor(() =>
      expect(screen.getByRole('link', { name: 'Download CSV' })).toHaveAttribute(
        'href',
        '/api/v1/wallet/finance/purchases?user_id=user-ada&limit=1000&format=csv',
      ),
    )
    await waitFor(() =>
      expect(requests.some((r) => new URL(r.url).searchParams.get('user_id') === 'user-ada')).toBe(
        true,
      ),
    )
  })

  it('links each transaction on the network of its own purchase', async () => {
    mount({
      'GET /api/v1/wallet/finance/purchases': () =>
        json([{ ...PURCHASE, network: 'base-sepolia' }]),
    })
    await openTab('Purchases')
    await screen.findByText('agent-research')
    expect(rowWith('agent-research').getByRole('link', { name: /0xbbbbbb/ })).toHaveAttribute(
      'href',
      `https://sepolia.basescan.org/tx/${TX}`,
    )
  })

  it('sends a date range, the end date inclusive', async () => {
    mount()
    await openTab('Purchases')
    await screen.findByText('agent-research')
    fireEvent.change(screen.getByLabelText('From'), { target: { value: '2026-10-01' } })
    fireEvent.change(screen.getByLabelText('To'), { target: { value: '2026-10-02' } })
    fireEvent.click(screen.getByRole('button', { name: 'Apply filters' }))
    await waitFor(() =>
      expect(
        requests.some((r) => {
          const params = new URL(r.url).searchParams
          return (
            params.get('since') === '2026-10-01T00:00:00Z' &&
            params.get('until') === '2026-10-03T00:00:00Z'
          )
        }),
      ).toBe(true),
    )
  })

  it('says when the table and the CSV are capped', async () => {
    const rows = Array.from({ length: 500 }, (_, i) => ({ ...PURCHASE, id: `p${i}` }))
    mount({ 'GET /api/v1/wallet/finance/purchases': () => json(rows) })
    await openTab('Purchases')
    expect(
      await screen.findByText(
        /Showing the newest 500 matching purchases — narrow the date range to see older ones/,
      ),
    ).toBeInTheDocument()
    expect(screen.getByText(/CSV holds at most 1000/)).toBeInTheDocument()
  })

  it('says nothing about a cap below the limit', async () => {
    mount()
    await openTab('Purchases')
    await screen.findByText('agent-research')
    expect(screen.queryByText(/Showing the newest/)).toBeNull()
  })

  it('shows an empty state', async () => {
    mount({ 'GET /api/v1/wallet/finance/purchases': () => json([]) })
    await openTab('Purchases')
    expect(await screen.findByText('No purchases match these filters.')).toBeInTheDocument()
  })

  it('shows a load failure readably', async () => {
    mount({
      'GET /api/v1/wallet/finance/purchases': () =>
        json({ detail: { code: 'wallet_grant_required' } }, 403),
    })
    await openTab('Purchases')
    expect(
      await screen.findByText(/Failed to load purchases: Wallet grant required/),
    ).toBeInTheDocument()
  })
})

describe('WalletPage merchants', () => {
  it('renders merchant spend when the server reports it', async () => {
    mount({
      'GET /api/v1/wallet/merchants': () =>
        json([
          {
            ...MERCHANT,
            spent_today_usd: '0.75',
            spent_month_usd: '9.25',
            outstanding_usd: '0.10',
          },
        ]),
    })
    await openTab('Merchants')
    await screen.findByText('Example API')
    const row = rowWith('Example API')
    expect(row.getByText('$0.75')).toBeInTheDocument()
    expect(row.getByText('$9.25')).toBeInTheDocument()
    expect(row.getByText('$0.10')).toBeInTheDocument()
  })

  it('blocks a merchant only with a reason', async () => {
    mount({
      'PATCH /api/v1/wallet/merchants/mer1': () =>
        json({ ...MERCHANT, status: 'blocked', status_reason: 'overcharging' }),
    })
    await openTab('Merchants')
    await screen.findByText('Example API')
    fireEvent.click(rowWith('Example API').getByRole('button', { name: 'Block' }))
    const confirm = await screen.findByRole('button', { name: 'Block merchant' })
    expect(confirm).toBeDisabled()
    fireEvent.change(screen.getByLabelText(/Reason/), { target: { value: 'overcharging' } })
    expect(confirm).toBeEnabled()
    fireEvent.click(confirm)
    await screen.findByText('Merchant blocked')
    expect(await bodyOf('PATCH', '/api/v1/wallet/merchants/mer1')).toEqual({
      status: 'blocked',
      reason: 'overcharging',
    })
  })

  it('unblocks a merchant only after a confirmation', async () => {
    mount({
      'GET /api/v1/wallet/merchants': () =>
        json([{ ...MERCHANT, status: 'blocked', status_reason: 'overcharging' }]),
      'PATCH /api/v1/wallet/merchants/mer1': () => json(MERCHANT),
    })
    await openTab('Merchants')
    await screen.findByText('Example API')
    fireEvent.click(rowWith('Example API').getByRole('button', { name: 'Unblock' }))
    expect(requests.some((r) => r.method === 'PATCH')).toBe(false)
    const dialog = screen.getByRole('dialog', { name: /Unblock Example API/ })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Unblock' }))
    await screen.findByText('Merchant reset to observed')
    expect(await bodyOf('PATCH', '/api/v1/wallet/merchants/mer1')).toEqual({ status: 'observed' })
  })

  it('demotes a merchant only after a confirmation', async () => {
    mount({
      'GET /api/v1/wallet/merchants': () =>
        json([{ ...MERCHANT, status: 'promoted', daily_usd: '1', monthly_usd: '10' }]),
      'PATCH /api/v1/wallet/merchants/mer1': () => json(MERCHANT),
    })
    await openTab('Merchants')
    await screen.findByText('Example API')
    fireEvent.click(rowWith('Example API').getByRole('button', { name: 'Demote' }))
    expect(requests.some((r) => r.method === 'PATCH')).toBe(false)
    const dialog = screen.getByRole('dialog', { name: /Demote Example API/ })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Demote' }))
    await screen.findByText('Merchant reset to observed')
  })

  it('shows a promote refusal readably', async () => {
    mount({
      'PATCH /api/v1/wallet/merchants/mer1': () =>
        json(
          { detail: { code: 'invalid_amount', message: 'daily_usd is not a decimal number' } },
          422,
        ),
    })
    await openTab('Merchants')
    await screen.findByText('Example API')
    fireEvent.click(rowWith('Example API').getByRole('button', { name: 'Promote' }))
    fireEvent.change(await screen.findByLabelText(/Daily ceiling/), { target: { value: 'x' } })
    fireEvent.change(screen.getByLabelText(/Monthly ceiling/), { target: { value: '10' } })
    fireEvent.click(screen.getByRole('button', { name: 'Promote merchant' }))
    expect(
      await screen.findByText(
        'The amount is not valid: daily_usd is not a decimal number (invalid_amount)',
      ),
    ).toBeInTheDocument()
  })
})

describe('WalletPage allowances', () => {
  it('edits a user allowance', async () => {
    mount({
      'PUT /api/v1/wallet/allowances/user-ada': () => json({ ...ALLOWANCE, frozen: true }),
    })
    await openTab('Allowances')
    await screen.findByText('$50.00')
    fireEvent.click(rowWith('$50.00').getByRole('button', { name: 'Edit' }))
    fireEvent.change(await screen.findByLabelText(/Daily limit/), { target: { value: '7' } })
    fireEvent.click(screen.getByRole('checkbox', { name: /Frozen/ }))
    fireEvent.click(screen.getByRole('button', { name: 'Save allowance' }))
    await screen.findByText('Allowance saved')
    expect(await bodyOf('PUT', '/api/v1/wallet/allowances/user-ada')).toEqual({
      daily_usd: '7',
      monthly_usd: '50.00',
      frozen: true,
    })
  })

  it('lists each allowance by email and name', async () => {
    mount()
    await openTab('Allowances')
    await screen.findByText('$50.00')
    const row = rowWith('$50.00')
    expect(row.getByText('ada@example.com')).toBeInTheDocument()
    expect(row.getByText('Ada Lovelace')).toBeInTheDocument()
  })

  it('sets a new allowance by email', async () => {
    mount()
    handlers.set('PUT /api/v1/wallet/allowances/bob%40example.com', () =>
      json({ ...ALLOWANCE, user_id: 'user-bob', email: 'bob@example.com' }),
    )
    await openTab('Allowances')
    await screen.findByText('$50.00')
    fireEvent.click(screen.getByRole('button', { name: 'Set allowance' }))
    fireEvent.change(await screen.findByLabelText(/Email/), {
      target: { value: 'bob@example.com' },
    })
    fireEvent.change(screen.getByLabelText(/Daily limit/), { target: { value: '1' } })
    fireEvent.change(screen.getByLabelText(/Monthly limit/), { target: { value: '5' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save allowance' }))
    await screen.findByText('Allowance saved')
  })
})

describe('WalletPage notices', () => {
  it('keeps the order the server sends', async () => {
    mount()
    await openTab('Notices')
    await screen.findByText('Newer notice')
    const titles = screen.getAllByText(/(Older|Newer) notice/).map((n) => n.textContent)
    expect(titles).toEqual(['Older notice', 'Newer notice'])
  })

  it('asks the server for the selected kind', async () => {
    mount()
    await openTab('Notices')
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

describe('WalletPage notices paging', () => {
  const page = (from: number, count: number) =>
    Array.from({ length: count }, (_, i) => ({
      id: `n${from + i}`,
      kind: 'wallet.topup',
      title: `Notice ${from + i}`,
      message: 'm',
      created_at: new Date(Date.UTC(2026, 9, 2, 8, 0, 0) - i * 1000).toISOString(),
      delivered_at: null,
    }))

  it('loads the next older page from the cursor and keeps the kind', async () => {
    mount({
      'GET /api/v1/wallet/notices': (r) => {
        const params = new URL(r.url).searchParams
        return json({ notices: params.get('before') ? page(1000, 2) : page(0, 200) })
      },
    })
    await openTab('Notices')
    await screen.findByText('Notice 0')
    fireEvent.click(screen.getByRole('button', { name: 'Load older' }))
    await screen.findByText('Notice 1000')
    expect(screen.getByText('Notice 0')).toBeTruthy()
    const cursor = requests.map((r) => new URL(r.url).searchParams).find((p) => p.get('before'))
    expect(cursor?.get('before')).toBe('2026-10-02T07:56:41.000Z')
    expect(cursor?.get('before_id')).toBe('n199')
    expect(screen.queryByRole('button', { name: 'Load older' })).toBeNull()
  })

  it('keeps the loaded notices when an older page fails', async () => {
    mount({
      'GET /api/v1/wallet/notices': (r) =>
        new URL(r.url).searchParams.get('before')
          ? json({ detail: 'boom' }, 500)
          : json({ notices: page(0, 200) }),
    })
    await openTab('Notices')
    await screen.findByText('Notice 0')
    fireEvent.click(screen.getByRole('button', { name: 'Load older' }))
    expect(await screen.findByText(/Failed to load older notices/)).toBeTruthy()
    expect(screen.getByText('Notice 0')).toBeTruthy()
  })

  it('offers no older page when the first one is not full', async () => {
    mount()
    await openTab('Notices')
    await screen.findByText('Newer notice')
    expect(screen.queryByRole('button', { name: 'Load older' })).toBeNull()
  })
})

describe('WalletPage security', () => {
  it('freezes the wallet after a confirmation', async () => {
    mount({
      'POST /api/v1/wallet/freeze': () =>
        json({ id: 'w1', address: ADDRESS, network: 'base-sepolia', status: 'frozen' }),
    })
    await openTab('Security')
    fireEvent.click(await screen.findByRole('button', { name: 'Freeze wallet' }))
    const dialog = screen.getByRole('dialog')
    expect(within(dialog).getByText(/every new Wallet Purchase is refused/)).toBeInTheDocument()
    fireEvent.click(within(dialog).getByRole('button', { name: 'Freeze' }))
    await screen.findByText('Wallet frozen')
    expect(requests.some((r) => r.method === 'POST' && r.url.endsWith('/freeze'))).toBe(true)
  })

  it('shows a freeze refusal readably', async () => {
    mount({
      'POST /api/v1/wallet/freeze': () => json({ detail: { code: 'wallet_not_active' } }, 409),
    })
    await openTab('Security')
    fireEvent.click(await screen.findByRole('button', { name: 'Freeze wallet' }))
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Freeze' }))
    expect(
      await screen.findByText('The wallet is not active (wallet_not_active)'),
    ).toBeInTheDocument()
  })
})

const USAGE = {
  key: 'acc1',
  total: 7,
  ok: 5,
  denied: 1,
  upstream_error: 1,
  timeout: 0,
  cancelled: 0,
  started: 0,
  unknown: 0,
}

const ACCESS = {
  access_id: 'acc1',
  adapter: 'apify',
  merchant_name: 'Apify',
  mcp_source_id: 'src1',
  status: 'active',
  expires_at: '2026-10-16T10:00:00Z',
  balance_usd: null,
  balance_status: 'unknown',
  balance_observed_at: null,
  sharing: { everyone: false, group_ids: ['grp-sales', 'grp-ops'], locked: true },
  group_names: { 'grp-sales': 'Sales', 'grp-ops': 'Operations' },
  buying_agent_id: 'agent-research',
  buying_agent_name: 'Research bot',
  funding_user_id: 'user-ada',
  funding_user_email: 'ada@example.com',
  funding_user_name: 'Ada Lovelace',
  purchase_id: 'p9',
  purchase_state: 'settled',
  tools: [],
  mutating_tools: [],
  is_manager: false,
  created_at: '2026-10-02T10:00:00Z',
  sharing_locked_by: 'admin-1',
  sharing_locked_at: '2026-10-03T10:00:00Z',
  revoked_by: null,
  revoked_at: null,
  revoked_reason: null,
  usage: USAGE,
  reprovisionable: false,
  generations: [
    {
      generation: 1,
      status: 'superseded',
      outcome: 'paid_lost_activation',
      amount_usd: '1.00',
      paid: true,
      purchase_id: 'p8',
      purchase_state: 'settled',
      created_at: '2026-10-02T10:00:00Z',
      activated_at: null,
      expires_at: null,
      failure_reason: null,
    },
    {
      generation: 2,
      status: 'active',
      outcome: 'active',
      amount_usd: '1.00',
      paid: true,
      purchase_id: 'p9',
      purchase_state: 'settled',
      created_at: '2026-10-02T11:00:00Z',
      activated_at: '2026-10-02T11:01:00Z',
      expires_at: '2026-10-16T10:00:00Z',
      failure_reason: null,
    },
  ],
}

const ACCESS_PATH = '/api/v1/wallet/finance/access'

function mountAccess(access: Record<string, unknown>, overrides: Record<string, Handler> = {}) {
  return mount({
    [`GET ${ACCESS_PATH}`]: () => json({ accesses: [access], next_offset: null }),
    ...overrides,
  })
}

describe('WalletPage access', () => {
  it('lists purchased access by name with an unknown balance never shown as zero', async () => {
    mountAccess(ACCESS)
    await openTab('Access')
    await screen.findByText('Research bot')
    const row = rowWith('Research bot')
    expect(row.getByText('Apify')).toBeInTheDocument()
    expect(row.getByText('Ada Lovelace')).toBeInTheDocument()
    expect(row.getByText('ada@example.com')).toBeInTheDocument()
    expect(row.getByText('Unknown')).toBeInTheDocument()
    expect(row.queryByText(/\$0/)).toBeNull()
    expect(row.getByText(/Sales, Operations/)).toBeInTheDocument()
    expect(row.getByText('Locked')).toBeInTheDocument()
    expect(row.getByText(/7 calls/)).toBeInTheDocument()
    expect(row.getByText(/5 succeeded/)).toBeInTheDocument()
    expect(row.getByText(/Paid, but a newer one became active first/)).toBeInTheDocument()
    expect(row.getByText(/Ready to call/)).toBeInTheDocument()
    expect(row.queryByText('agent-research')).toBeNull()
    expect(row.queryByText('user-ada')).toBeNull()
  })

  it('shows a known balance with the time it was observed', async () => {
    mountAccess({
      ...ACCESS,
      balance_status: 'ok',
      balance_usd: '0.75',
      balance_observed_at: '2026-10-03T09:00:00Z',
    })
    await openTab('Access')
    await screen.findByText('Research bot')
    const row = rowWith('Research bot')
    expect(row.getByText('$0.75')).toBeInTheDocument()
    expect(row.getByText(/as of/)).toBeInTheDocument()
  })

  it('explains a failed access in plain language', async () => {
    mountAccess({ ...ACCESS, status: 'failed', generations: [] })
    await openTab('Access')
    await screen.findByText('Research bot')
    expect(rowWith('Research bot').getByText(/did not complete/)).toBeInTheDocument()
  })

  it('revokes only with a reason and after a confirmation', async () => {
    mountAccess(ACCESS, {
      [`PUT ${ACCESS_PATH}/acc1/revocation`]: () => json({ ...ACCESS, status: 'revoked' }),
    })
    await openTab('Access')
    await screen.findByText('Research bot')
    fireEvent.click(rowWith('Research bot').getByRole('button', { name: 'Revoke' }))
    expect(requests.some((r) => r.method === 'PUT')).toBe(false)
    const dialog = screen.getByRole('dialog', { name: /Revoke Apify access/ })
    const confirm = within(dialog).getByRole('button', { name: 'Revoke' })
    expect(confirm).toBeDisabled()
    fireEvent.change(within(dialog).getByLabelText(/Reason/), { target: { value: 'left team' } })
    expect(confirm).toBeEnabled()
    fireEvent.click(confirm)
    expect(await screen.findByText(/Access revoked/)).toBeInTheDocument()
    expect(await bodyOf('PUT', `${ACCESS_PATH}/acc1/revocation`)).toEqual({ reason: 'left team' })
  })

  it('narrows only within the current sharing and locks it', async () => {
    mountAccess(ACCESS, {
      [`PUT ${ACCESS_PATH}/acc1/sharing`]: () =>
        json({ ...ACCESS, sharing: { everyone: false, group_ids: ['grp-sales'], locked: true } }),
    })
    await openTab('Access')
    await screen.findByText('Research bot')
    fireEvent.click(rowWith('Research bot').getByRole('button', { name: 'Narrow' }))
    const dialog = screen.getByRole('dialog', { name: /Narrow who may call Apify access/ })
    expect(within(dialog).queryByLabelText('Everyone')).toBeNull()
    fireEvent.click(within(dialog).getByLabelText('Operations'))
    fireEvent.click(within(dialog).getByRole('button', { name: 'Narrow and lock' }))
    expect(await screen.findByText(/Sharing narrowed and locked/)).toBeInTheDocument()
    expect(await bodyOf('PUT', `${ACCESS_PATH}/acc1/sharing`)).toEqual({
      sharing: ['group:grp-sales'],
    })
  })

  it('shows each purchased access once when a newer purchase shifts the pages', async () => {
    mountAccess(ACCESS, {
      [`GET ${ACCESS_PATH}`]: (r) =>
        new URL(r.url).searchParams.get('offset') === '100'
          ? json({
              accesses: [
                { ...ACCESS, buying_agent_name: 'Research bot v2' },
                { ...ACCESS, access_id: 'acc2', buying_agent_name: 'Older bot' },
              ],
              next_offset: null,
            })
          : json({ accesses: [ACCESS], next_offset: 100 }),
    })
    await openTab('Access')
    await screen.findByText('Research bot')
    fireEvent.click(screen.getByRole('button', { name: 'Load more' }))
    await screen.findByText('Older bot')
    expect(screen.getAllByText(/Research bot/)).toHaveLength(1)
    expect(screen.getByText('Research bot v2')).toBeInTheDocument()
  })

  it('loads more purchased access and keeps finance actions on older rows', async () => {
    mountAccess(ACCESS, {
      [`GET ${ACCESS_PATH}`]: (r) =>
        new URL(r.url).searchParams.get('offset') === '100'
          ? json({
              accesses: [{ ...ACCESS, access_id: 'acc2', buying_agent_name: 'Older bot' }],
              next_offset: null,
            })
          : json({ accesses: [ACCESS], next_offset: 100 }),
      [`DELETE ${ACCESS_PATH}/acc2/sharing-lock`]: () => new Response(null, { status: 204 }),
    })
    await openTab('Access')
    await screen.findByText('Research bot')
    expect(screen.queryByText('Older bot')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Load more' }))
    await screen.findByText('Older bot')
    expect(screen.getByText('Research bot')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Load more' })).toBeNull()
    fireEvent.click(rowWith('Older bot').getByRole('button', { name: 'Unlock' }))
    const dialog = screen.getByRole('dialog', { name: /Unlock sharing of Apify access/ })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Unlock' }))
    expect(await screen.findByText(/Sharing unlocked/)).toBeInTheDocument()
    expect(
      requests.some(
        (r) =>
          r.method === 'DELETE' && new URL(r.url).pathname === `${ACCESS_PATH}/acc2/sharing-lock`,
      ),
    ).toBe(true)
  })

  it('unlocks a locked access after a confirmation', async () => {
    mountAccess(ACCESS, {
      [`DELETE ${ACCESS_PATH}/acc1/sharing-lock`]: () => new Response(null, { status: 204 }),
    })
    await openTab('Access')
    await screen.findByText('Research bot')
    fireEvent.click(rowWith('Research bot').getByRole('button', { name: 'Unlock' }))
    const dialog = screen.getByRole('dialog', { name: /Unlock sharing of Apify access/ })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Unlock' }))
    expect(await screen.findByText(/Sharing unlocked/)).toBeInTheDocument()
    expect(
      requests.some(
        (r) =>
          r.method === 'DELETE' && new URL(r.url).pathname === `${ACCESS_PATH}/acc1/sharing-lock`,
      ),
    ).toBe(true)
  })

  it('offers reprovision only when the access is reprovisionable', async () => {
    mountAccess(ACCESS)
    await openTab('Access')
    await screen.findByText('Research bot')
    expect(rowWith('Research bot').queryByRole('button', { name: 'Reprovision' })).toBeNull()
  })

  it('reprovisions a paid failed access and shows the refusal readably', async () => {
    mountAccess(
      { ...ACCESS, status: 'provisioning_failed', reprovisionable: true },
      {
        [`POST ${ACCESS_PATH}/acc1/provisioning`]: () =>
          json({ error: 'nothing_to_reprovision', message: 'nothing_to_reprovision' }, 409),
      },
    )
    await openTab('Access')
    await screen.findByText('Research bot')
    expect(rowWith('Research bot').getByText(/setup failed/)).toBeInTheDocument()
    fireEvent.click(rowWith('Research bot').getByRole('button', { name: 'Reprovision' }))
    const dialog = screen.getByRole('dialog', { name: /Reprovision Apify access/ })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Reprovision' }))
    expect(
      await screen.findByText(/Nothing to reprovision \(nothing_to_reprovision\)/),
    ).toBeInTheDocument()
    expect(requests.some((r) => r.method === 'POST' && r.url.endsWith('/acc1/provisioning'))).toBe(
      true,
    )
  })

  it('reports a failed reprovision as failed, never as reprovisioned', async () => {
    mountAccess(
      { ...ACCESS, status: 'provisioning_failed', reprovisionable: true },
      {
        [`POST ${ACCESS_PATH}/acc1/provisioning`]: () =>
          json(
            {
              error: 'reprovision_failed',
              detail: 'The retry did not activate the access (validation_failed).',
            },
            503,
          ),
      },
    )
    await openTab('Access')
    await screen.findByText('Research bot')
    fireEvent.click(rowWith('Research bot').getByRole('button', { name: 'Reprovision' }))
    const dialog = screen.getByRole('dialog', { name: /Reprovision Apify access/ })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Reprovision' }))
    expect(
      (await screen.findAllByText(/Reprovision failed: Reprovisioning failed at the merchant/))
        .length,
    ).toBeGreaterThan(0)
    expect(screen.queryByText(/Access reprovisioned/)).toBeNull()
  })
})
