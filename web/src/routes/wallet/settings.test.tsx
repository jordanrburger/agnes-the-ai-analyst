import { fireEvent, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import {
  FREEZE_RESULT,
  LOW_BALANCE,
  OVERVIEW_FROZEN,
  OVERVIEW_HALTED,
  OVERVIEW_READER,
  OVERVIEW_V2,
  WALLET_STATE,
} from '../../features/wallet/testing/fixtures'
import {
  bodyOf,
  json,
  renderAt,
  requestsTo,
  stubFetch,
} from '../../features/wallet/testing/harness'

stubFetch()

const PAGE = '/wallet/settings'

function section(id: string) {
  return within(document.getElementById(id) as HTMLElement)
}

const NOTICE_SETTINGS = {
  email_mode: 'all',
  muted_kinds: [],
  mutable_kinds: [
    { kind: 'wallet.topup', label: 'Agent Wallet topped up' },
    { kind: 'merchant.new', label: 'New Merchant paid' },
  ],
  eligible_for: 'wallet_notices',
  email_available: true,
  explanation: 'You receive every Agent Wallet notice.',
}

function noticeSettings(overrides: Record<string, unknown> = {}) {
  return { 'GET /api/v1/wallet/notice-settings': () => json({ ...NOTICE_SETTINGS, ...overrides }) }
}

const RESUME_RESULT = {
  ...FREEZE_RESULT,
  before: { ...WALLET_STATE, scan_halted_reason: 'rpc_mismatch' },
  after: WALLET_STATE,
}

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
    const security = section('security')
    expect(security.getByText('Ada Lovelace')).toBeInTheDocument()
    expect(security.getByText('2026-10-03 09:00:00 UTC')).toBeInTheDocument()
    expect(security.getByText('Unknown merchant charged twice')).toBeInTheDocument()
  })

  it('says so when no freeze was ever recorded', async () => {
    renderAt(PAGE, { 'GET /api/v1/wallet/overview': () => json(OVERVIEW_V2) })
    await screen.findByRole('heading', { name: 'Freeze the wallet' })
    const security = section('security')
    expect(security.getByText('No freeze history recorded')).toBeInTheDocument()
    expect(security.queryByText('Changed by')).toBeNull()
    expect(security.queryByText('Nobody')).toBeNull()
    expect(security.queryByText('None given')).toBeNull()
  })

  it('points to narrower controls for one person or agent', async () => {
    renderAt(PAGE)
    await screen.findByRole('heading', { name: 'Freeze the wallet' })
    const security = section('security')
    expect(security.getByRole('link', { name: 'Allowances' })).toHaveAttribute(
      'href',
      '/wallet/allowances',
    )
    expect(security.getByRole('link', { name: 'Mandates' })).toHaveAttribute(
      'href',
      '/wallet/mandates',
    )
  })

  it('shows block detail only here', async () => {
    renderAt(PAGE)
    await screen.findByRole('heading', { name: 'Reconciliation' })
    const reconciliation = section('reconciliation')
    expect(reconciliation.getByText('Current')).toBeInTheDocument()
    expect(reconciliation.getByText('123,456')).toBeInTheDocument()
    expect(
      reconciliation.getByText('$125.50 (observed 2026-10-04 10:00:00 UTC)'),
    ).toBeInTheDocument()
    expect(
      reconciliation.getByRole('link', { name: 'Open the reconciliation view' }),
    ).toHaveAttribute('href', '/wallet/reconciliation')
    expect(reconciliation.queryByRole('button', { name: 'Resume reconciliation' })).toBeNull()
  })

  it('resume needs control rights and shows the result', async () => {
    renderAt(PAGE, {
      'GET /api/v1/wallet/overview': () => json(OVERVIEW_HALTED),
      'POST /api/v1/wallet/resume-scan': () => json(RESUME_RESULT),
    })
    await screen.findByRole('heading', { name: 'Reconciliation' })
    const reconciliation = section('reconciliation')
    expect(reconciliation.getByText('Halted')).toBeInTheDocument()
    expect(reconciliation.getByText('RPC mismatch')).toBeInTheDocument()
    expect(screen.getAllByRole('button', { name: 'Resume reconciliation' })).toHaveLength(1)
    fireEvent.click(reconciliation.getByRole('button', { name: 'Resume reconciliation' }))
    const dialog = within(
      await screen.findByRole('dialog', { name: 'Resume wallet reconciliation' }),
    )
    await dialog.findByText(/Remaining Exposure/)
    const exposure = requestsTo('GET', '/api/v1/wallet/finance/exposure')
    expect(new URL(exposure[0]!.url).searchParams.get('scope')).toBe('wallet')
    const confirm = dialog.getByRole('button', { name: 'Resume reconciliation' })
    expect(confirm).toBeDisabled()
    fireEvent.change(dialog.getByLabelText('Reason (required)'), {
      target: { value: 'Checked the RPC node' },
    })
    fireEvent.click(confirm)
    expect(
      await screen.findByRole('dialog', { name: 'Reconciliation resumed' }),
    ).toBeInTheDocument()
    expect(await bodyOf('POST', '/api/v1/wallet/resume-scan')).toEqual({
      reason: 'Checked the RPC node',
    })
  })

  it('reads a resume-scan refusal readably', async () => {
    renderAt(PAGE, {
      'GET /api/v1/wallet/overview': () => json(OVERVIEW_HALTED),
      'POST /api/v1/wallet/resume-scan': () => json({ detail: { code: 'scan_not_halted' } }, 409),
    })
    await screen.findByRole('heading', { name: 'Reconciliation' })
    fireEvent.click(
      section('reconciliation').getByRole('button', { name: 'Resume reconciliation' }),
    )
    const dialog = within(
      await screen.findByRole('dialog', { name: 'Resume wallet reconciliation' }),
    )
    fireEvent.change(dialog.getByLabelText('Reason (required)'), {
      target: { value: 'Checked' },
    })
    fireEvent.click(dialog.getByRole('button', { name: 'Resume reconciliation' }))
    expect(
      await screen.findByText('Reconciliation is not halted (scan_not_halted)'),
    ).toBeInTheDocument()
  })

  it('a reader cannot resume reconciliation', async () => {
    renderAt(PAGE, {
      'GET /api/v1/wallet/overview': () => json({ ...OVERVIEW_HALTED, can_control: false }),
    })
    await screen.findByRole('heading', { name: 'Reconciliation' })
    const reconciliation = section('reconciliation')
    expect(reconciliation.queryByRole('button', { name: 'Resume reconciliation' })).toBeNull()
    expect(
      reconciliation.getByText('Someone who manages the Agent Wallet must resume reconciliation.'),
    ).toBeInTheDocument()
    expect(requestsTo('POST', '/api/v1/wallet/resume-scan')).toHaveLength(0)
  })

  it('explains reader access', async () => {
    renderAt(PAGE, { 'GET /api/v1/wallet/overview': () => json(OVERVIEW_READER) })
    await screen.findByRole('heading', { name: 'Who has access' })
    const access = section('access')
    expect(
      access.getByText('Finance Readers can read and export; grant it in Access.'),
    ).toBeInTheDocument()
    expect(access.getByText('Agent Wallet finance reader')).toBeInTheDocument()
    expect(access.getByRole('link', { name: 'Open Access' })).toHaveAttribute(
      'href',
      '/admin/access',
    )
    expect(access.getByText('You can read and export, but not use controls.')).toBeInTheDocument()
  })

  it('funding section is the low-balance banner target', async () => {
    renderAt(PAGE, {
      'GET /api/v1/wallet/overview': () => json({ ...OVERVIEW_V2, action_items: [LOW_BALANCE] }),
    })
    const link = await screen.findByRole('link', { name: 'Fund the wallet' })
    const target = link.getAttribute('href')?.split('#')[1] ?? ''
    expect(target).toBe('funding')
    const funding = section(target)
    expect(funding.getByRole('region', { name: 'Fund the wallet' })).toBeInTheDocument()
    expect(funding.getByRole('button', { name: 'Copy address' })).toBeInTheDocument()
  })

  it('saves the email mode', async () => {
    renderAt(PAGE, {
      ...noticeSettings(),
      'PUT /api/v1/wallet/notice-settings': () =>
        json({ ...NOTICE_SETTINGS, email_mode: 'urgent' }),
    })
    await screen.findByRole('heading', { name: 'Notifications' })
    const notifications = section('notifications')
    expect(await notifications.findByRole('radio', { name: /Every notice/ })).toBeChecked()
    fireEvent.click(notifications.getByRole('radio', { name: /Urgent only/ }))
    fireEvent.click(notifications.getByRole('button', { name: 'Save notification settings' }))
    expect(await notifications.findByText('Notification settings saved.')).toBeInTheDocument()
    expect(await bodyOf('PUT', '/api/v1/wallet/notice-settings')).toEqual({
      email_mode: 'urgent',
      muted_kinds: [],
    })
    expect(notifications.getByRole('radio', { name: /Urgent only/ })).toBeChecked()
  })

  it('hides chosen informational kinds with visible labels in one save', async () => {
    renderAt(PAGE, {
      ...noticeSettings({ muted_kinds: ['merchant.new'] }),
      'PUT /api/v1/wallet/notice-settings': () =>
        json({ ...NOTICE_SETTINGS, muted_kinds: ['merchant.new', 'wallet.topup'] }),
    })
    await screen.findByRole('heading', { name: 'Notifications' })
    const notifications = section('notifications')
    expect(await notifications.findByText('Agent Wallet topped up')).toBeVisible()
    expect(notifications.getByText('New Merchant paid')).toBeVisible()
    expect(notifications.getByRole('checkbox', { name: 'New Merchant paid' })).toBeChecked()
    fireEvent.click(notifications.getByRole('checkbox', { name: 'Agent Wallet topped up' }))
    expect(
      notifications.getByText(/Urgent notices and anything in Needs action always reach you/),
    ).toBeInTheDocument()
    fireEvent.click(notifications.getByRole('button', { name: 'Save notification settings' }))
    expect(await notifications.findByText('Notification settings saved.')).toBeInTheDocument()
    expect(await bodyOf('PUT', '/api/v1/wallet/notice-settings')).toEqual({
      email_mode: 'all',
      muted_kinds: ['merchant.new', 'wallet.topup'],
    })
  })

  it('explains the preference as a filter on notices you already receive', async () => {
    renderAt(PAGE, noticeSettings(), { brand: 'Acme' })
    await screen.findByRole('heading', { name: 'Notifications' })
    const notifications = section('notifications')
    expect(await notifications.findByText('You receive wallet notices')).toBeInTheDocument()
    expect(
      notifications.getByText(
        'This filters which of the notices you already receive are also emailed. It does not subscribe you to more notices, and every notice still appears in Acme.',
      ),
    ).toBeInTheDocument()
  })

  it('a Funding User without wallet access sees only their own notification preference', async () => {
    renderAt(PAGE, {
      ...noticeSettings({ eligible_for: 'addressed_only' }),
      'GET /api/v1/wallet/overview': () => json({ detail: 'Access denied' }, 403),
    })
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Wallet notifications' }),
    ).toBeTruthy()
    const notifications = section('notifications')
    expect(await notifications.findByRole('radio', { name: /Every notice/ })).toBeChecked()
    expect(screen.queryByRole('button', { name: 'Freeze wallet' })).toBeNull()
    expect(screen.queryByRole('link', { name: 'Purchases' })).toBeNull()
    expect(document.getElementById('funding')).toBeNull()
  })

  it('shows no manager header or tabs while access is still unknown', async () => {
    renderAt(PAGE, {
      ...noticeSettings({ eligible_for: 'addressed_only' }),
      'GET /api/v1/wallet/overview': () => new Promise<Response>(() => {}),
    })
    expect(await screen.findByText('Loading…')).toBeTruthy()
    expect(screen.queryByRole('link', { name: 'Purchases' })).toBeNull()
    expect(screen.getByRole('heading', { level: 1 }).textContent).toBe('Wallet settings')
    expect(screen.queryByRole('heading', { name: 'Agent Wallet' })).toBeNull()
    expect(screen.queryByRole('heading', { name: 'Notifications' })).toBeNull()
  })

  it('shows email unavailable without smtp', async () => {
    renderAt(PAGE, noticeSettings({ email_available: false }))
    await screen.findByRole('heading', { name: 'Notifications' })
    const notifications = section('notifications')
    expect(
      await notifications.findByText('Email is not configured on this instance'),
    ).toBeInTheDocument()
    for (const radio of notifications.getAllByRole('radio')) expect(radio).toBeDisabled()
    expect(notifications.getByRole('button', { name: 'Save notification settings' })).toBeEnabled()
  })

  it('explains addressed-only eligibility for readers', async () => {
    renderAt(PAGE, {
      'GET /api/v1/wallet/overview': () => json(OVERVIEW_READER),
      ...noticeSettings({ eligible_for: 'addressed_only' }),
    })
    await screen.findByRole('heading', { name: 'Notifications' })
    const notifications = section('notifications')
    expect(
      await notifications.findByText('You receive only notices addressed to you'),
    ).toBeInTheDocument()
    expect(notifications.queryByText('You receive wallet notices')).toBeNull()
  })

  it('reads a refused email preference readably', async () => {
    renderAt(PAGE, {
      ...noticeSettings(),
      'PUT /api/v1/wallet/notice-settings': () =>
        json({ detail: { code: 'invalid_email_mode' } }, 422),
    })
    await screen.findByRole('heading', { name: 'Notifications' })
    const notifications = section('notifications')
    fireEvent.click(await notifications.findByRole('radio', { name: /No email/ }))
    fireEvent.click(notifications.getByRole('button', { name: 'Save notification settings' }))
    expect(await notifications.findByRole('alert')).toHaveTextContent(
      'Could not save the notification settings',
    )
  })
})
