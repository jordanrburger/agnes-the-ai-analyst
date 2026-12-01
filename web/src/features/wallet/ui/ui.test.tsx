import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { Address } from './Address'
import { AsOf } from './AsOf'
import { ContainmentDialog } from './ContainmentDialog'
import { ControlResult } from './ControlResult'
import { METRIC_DEFINITIONS } from './definitions'
import { AgentName, PersonName } from './Identity'
import { MetricLabel } from './MetricLabel'
import { money } from './money'
import { DELIVERY_OUTCOME_TEXT, MERCHANT_STATUS_TEXT, PAYMENT_STATE_TEXT } from './states'
import type { ExposureView } from './types'

const EXPOSURE: ExposureView = {
  scope: 'wallet',
  id: null,
  reserved_usd: '0.25',
  signed_usd: '1.000001',
  count: 3,
  as_of: '2026-10-04T12:30:00Z',
}

function stubClipboard() {
  const writeText = vi.fn().mockResolvedValue(undefined)
  Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
  return writeText
}

afterEach(() => {
  vi.restoreAllMocks()
})

describe('money', () => {
  it('money keeps every decimal', () => {
    expect(money('0.000001')).toBe('$0.000001')
    expect(money('1234.500000')).toBe('$1234.500000')
    expect(money('0')).toBe('$0')
  })

  it('money shows unknown for null', () => {
    expect(money(null)).toBe('Unknown')
    expect(money(undefined)).toBe('Unknown')
    expect(money('')).toBe('Unknown')
  })

  it('money keeps the sign of a negative amount', () => {
    expect(money('-0.5')).toBe('-$0.5')
  })
})

describe('identity', () => {
  it('PersonName shows a deleted user and keeps the id available to copy', async () => {
    const user = userEvent.setup()
    const writeText = stubClipboard()
    render(<PersonName person={{ id: 'u_42', name: null, email: null, deleted: true }} />)
    expect(screen.getByText('Deleted user')).toBeVisible()
    expect(screen.queryByText(/u_42/)).not.toBeInTheDocument()
    expect(screen.getByTitle('u_42')).toContainElement(screen.getByText('Deleted user'))
    await user.click(screen.getByRole('button', { name: 'Copy ID' }))
    expect(writeText).toHaveBeenCalledWith('u_42')
  })

  it('PersonName shows the current name and the same id', async () => {
    const user = userEvent.setup()
    const writeText = stubClipboard()
    render(
      <PersonName
        person={{ id: 'u_7', name: 'Jana Nová', email: 'jana@example.com', deleted: false }}
      />,
    )
    expect(screen.getByText('Jana Nová')).toBeInTheDocument()
    expect(screen.queryByText(/u_7/)).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Copy ID' }))
    expect(writeText).toHaveBeenCalledWith('u_7')
  })

  it('PersonName puts the email muted under the name and the icon copy button beside it', () => {
    render(
      <PersonName
        detail
        person={{ id: 'u_9', name: 'Jana Nová', email: 'jana@example.com', deleted: false }}
      />,
    )
    const copy = screen.getByRole('button', { name: 'Copy ID' })
    expect(copy).toHaveAttribute('title', 'Copy ID')
    expect(copy).toHaveTextContent('')
    const line = screen.getByText('Jana Nová').parentElement as HTMLElement
    expect(line).toContainElement(copy)
    expect(line).toHaveClass('tw:whitespace-nowrap')
    expect(screen.getByText('jana@example.com')).toHaveClass('tw:text-muted-foreground')
    expect(line).not.toContainElement(screen.getByText('jana@example.com'))
  })

  it('PersonName falls back to the email', () => {
    render(
      <PersonName person={{ id: 'u_8', name: null, email: 'x@example.com', deleted: false }} />,
    )
    expect(screen.getByText('x@example.com')).toBeInTheDocument()
  })

  it('PersonName shows nobody for a missing person', () => {
    render(<PersonName person={null} />)
    expect(screen.getByText('Nobody')).toBeInTheDocument()
  })

  it('AgentName shows a deleted agent with the id', () => {
    render(<AgentName agent={{ id: 'a_1', name: null, deleted: true }} />)
    expect(screen.getByText('Deleted agent · a_1')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Copy ID' })).toBeInTheDocument()
  })
})

describe('AsOf', () => {
  it('states the observation time in UTC', () => {
    render(<AsOf at="2026-10-04T12:30:05Z" />)
    expect(screen.getByText('As of 2026-10-04 12:30:05 UTC')).toBeInTheDocument()
  })

  it('says the time is unknown when missing', () => {
    render(<AsOf at={null} />)
    expect(screen.getByText('As of: time unknown')).toBeInTheDocument()
  })
})

describe('Address', () => {
  it('Address shortens and copies the full value', async () => {
    const user = userEvent.setup()
    const writeText = stubClipboard()
    const value = '0x1234567890abcdef1234567890abcdef12345678'
    render(<Address value={value} network="base" />)
    expect(screen.getByText('0x1234…5678')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /explorer/i })).toHaveAttribute(
      'href',
      `https://basescan.org/address/${value}`,
    )
    await user.click(screen.getByRole('button', { name: 'Copy address' }))
    expect(writeText).toHaveBeenCalledWith(value)
  })

  it('Address offers no explorer for an unknown network', () => {
    render(<Address value="0x1234567890abcdef1234567890abcdef12345678" network="other" />)
    expect(screen.queryByRole('link')).not.toBeInTheDocument()
  })
})

describe('definitions', () => {
  it('MetricLabel opens the definition', async () => {
    const user = userEvent.setup()
    render(<MetricLabel id="pending" />)
    const toggle = screen.getByRole('button', { name: 'Pending Purchases' })
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
    expect(screen.queryByText(METRIC_DEFINITIONS.pending.definition)).not.toBeInTheDocument()
    await user.click(toggle)
    expect(toggle).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getByText(METRIC_DEFINITIONS.pending.definition)).toBeInTheDocument()
  })

  it('every metric names its date basis', () => {
    for (const metric of Object.values(METRIC_DEFINITIONS)) {
      expect(['reservation', 'chain', 'live', 'ledger']).toContain(metric.basis)
      expect(metric.definition.length).toBeGreaterThan(0)
    }
  })

  it('state texts use the glossary words', () => {
    expect(MERCHANT_STATUS_TEXT.promoted).toBe('Custom limits')
    expect(MERCHANT_STATUS_TEXT.observed).toBe('Standard limits')
    expect(PAYMENT_STATE_TEXT.released).not.toMatch(/refund/i)
    expect(Object.values(DELIVERY_OUTCOME_TEXT).join(' ')).not.toMatch(/success/i)
    expect(DELIVERY_OUTCOME_TEXT.response_received).toBe('Response received')
  })
})

describe('ContainmentDialog', () => {
  it('ContainmentDialog requires a reason when asked', async () => {
    const onConfirm = vi.fn()
    const user = userEvent.setup()
    render(
      <ContainmentDialog
        open
        control="freeze_wallet"
        scopeLabel="Agent Wallet"
        exposure={EXPOSURE}
        reasonRequired
        busy={false}
        onCancel={() => {}}
        onConfirm={onConfirm}
      />,
    )
    const dialog = screen.getByRole('dialog')
    const confirm = within(dialog).getByRole('button', { name: 'Freeze wallet' })
    expect(confirm).toBeDisabled()
    await user.type(within(dialog).getByLabelText(/Reason/), '   ')
    expect(confirm).toBeDisabled()
    await user.type(within(dialog).getByLabelText(/Reason/), 'Suspicious outflow')
    expect(confirm).toBeEnabled()
    await user.click(confirm)
    expect(onConfirm).toHaveBeenCalledWith('Suspicious outflow')
  })

  it('ContainmentDialog states what keeps running', () => {
    render(
      <ContainmentDialog
        open
        control="freeze_wallet"
        scopeLabel="Agent Wallet"
        exposure={EXPOSURE}
        reasonRequired
        busy={false}
        onCancel={() => {}}
        onConfirm={() => {}}
      />,
    )
    const dialog = screen.getByRole('dialog')
    expect(within(dialog).getByText('Signed payments can still settle')).toBeInTheDocument()
    expect(
      within(dialog).getByText('Purchased access already paid for keeps working'),
    ).toBeInTheDocument()
    expect(within(dialog).getByText('$1.000001')).toBeInTheDocument()
    expect(within(dialog).getByText(/Remaining Exposure/)).toBeInTheDocument()
  })

  it('ContainmentDialog shows unknown exposure, never zero', () => {
    render(
      <ContainmentDialog
        open
        control="block_merchant"
        scopeLabel="api.example.com"
        exposure={null}
        exposureError="chain_unavailable"
        reasonRequired
        busy={false}
        onCancel={() => {}}
        onConfirm={() => {}}
      />,
    )
    const dialog = screen.getByRole('dialog')
    expect(within(dialog).getByText(/Unknown/)).toBeInTheDocument()
    expect(within(dialog).queryByText('$0')).not.toBeInTheDocument()
    expect(within(dialog).queryByText(/Purchased access/)).not.toBeInTheDocument()
  })

  it('ContainmentDialog sends an optional reason as empty text', async () => {
    const onConfirm = vi.fn()
    const user = userEvent.setup()
    render(
      <ContainmentDialog
        open
        control="unfreeze_wallet"
        scopeLabel="Agent Wallet"
        exposure={EXPOSURE}
        reasonRequired={false}
        busy={false}
        onCancel={() => {}}
        onConfirm={onConfirm}
      />,
    )
    await user.click(screen.getByRole('button', { name: 'Unfreeze wallet' }))
    expect(onConfirm).toHaveBeenCalledWith('')
  })
})

describe('ControlResult', () => {
  it('ControlResult shows exposure after the action', () => {
    render(
      <ControlResult
        before={{ status: 'active', status_reason: null }}
        after={{ status: 'frozen', status_reason: 'Suspicious outflow' }}
        exposure={EXPOSURE}
      />,
    )
    expect(screen.getByText('Status')).toBeInTheDocument()
    expect(screen.getByText('active')).toBeInTheDocument()
    expect(screen.getByText('frozen')).toBeInTheDocument()
    expect(screen.getByText('Suspicious outflow')).toBeInTheDocument()
    expect(screen.getByText(/Remaining Exposure after the action/)).toBeInTheDocument()
    expect(screen.getByText('$1.000001')).toBeInTheDocument()
    expect(screen.getByText('$0.25')).toBeInTheDocument()
  })

  it('ControlResult shows exposure before and after the action', () => {
    render(
      <ControlResult
        before={{ status: 'active' }}
        after={{ status: 'frozen' }}
        exposureBefore={{ ...EXPOSURE, signed_usd: '7.25', count: 9 }}
        exposure={EXPOSURE}
      />,
    )
    const before = screen.getByRole('region', { name: 'Remaining Exposure before the action' })
    const after = screen.getByRole('region', { name: 'Remaining Exposure after the action' })
    expect(within(before).getByText('$7.25')).toBeInTheDocument()
    expect(within(before).getByText('9')).toBeInTheDocument()
    expect(within(after).getByText('$1.000001')).toBeInTheDocument()
    expect(before.compareDocumentPosition(after) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })

  it('ControlResult says when nothing changed', () => {
    render(
      <ControlResult
        before={{ status: 'active' }}
        after={{ status: 'active' }}
        exposure={EXPOSURE}
      />,
    )
    expect(screen.getByText('Nothing changed')).toBeInTheDocument()
  })
})
