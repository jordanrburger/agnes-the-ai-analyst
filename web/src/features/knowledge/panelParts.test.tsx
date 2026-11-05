import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { ReportFooter, composeBar, pageActions, stripTitlePrefix } from './panelParts'

const target = { type: 'metric', id: 'm', name: 'Revenue' } as const

describe('stripTitlePrefix', () => {
  it('drops a leading name followed by a dash or colon', () => {
    expect(stripTitlePrefix('Revenue — money in', 'Revenue')).toBe('Money in')
    expect(stripTitlePrefix('revenue: money in', 'Revenue')).toBe('Money in')
    expect(stripTitlePrefix('Revenue - money in', 'Revenue')).toBe('Money in')
  })

  it('keeps text that merely starts with the name', () => {
    expect(stripTitlePrefix('Revenue is money in', 'Revenue')).toBe('Revenue is money in')
    expect(stripTitlePrefix('Revenue —', 'Revenue')).toBe('Revenue —')
    expect(stripTitlePrefix('Money in', 'Revenue')).toBe('Money in')
  })
})

describe('composeBar', () => {
  const labels = (menu: { label: string }[] | undefined) => (menu ?? []).map((i) => i.label)

  it('shows Ask Agnes alone when the viewer has no role action', () => {
    const bar = composeBar({ onAsk: vi.fn(), report: vi.fn(), target })
    render(<>{bar.buttons}</>)
    expect(screen.getAllByRole('button')).toHaveLength(1)
    expect(screen.getByRole('button', { name: 'Ask Agnes about it' })).toBeInTheDocument()
    expect(labels(bar.menu)).toEqual(['Report or ask'])
  })

  it('shows the role action alone and moves Ask, Report and danger items into the menu', () => {
    const bar = composeBar({
      primary: <button type="button">Confirm</button>,
      menu: [{ label: 'Retire…', danger: true }, { label: 'Supersede…' }],
      onAsk: vi.fn(),
      report: vi.fn(),
      target,
    })
    render(<>{bar.buttons}</>)
    expect(screen.getAllByRole('button')).toHaveLength(1)
    expect(labels(bar.menu)).toEqual([
      'Supersede…',
      'Ask Agnes about it',
      'Report or ask',
      'Retire…',
    ])
    expect(bar.menu?.[3]?.separator).toBe(true)
  })

  it('leaves Report or ask out when reporting is off', () => {
    expect(composeBar({ onAsk: vi.fn(), target }).menu).toBeUndefined()
  })
})

describe('pageActions', () => {
  it('puts the role action first and Ask Agnes only when there is none', () => {
    const withRole = pageActions({
      primary: <button type="button">Decide</button>,
      onAsk: vi.fn(),
      target,
    })
    expect(withRole.primaryAction).toBeDefined()
    expect(withRole.secondaryAction).toBeUndefined()
    const without = pageActions({ onAsk: vi.fn(), target })
    expect(without.primaryAction).toBeUndefined()
    expect(without.secondaryAction).toBeDefined()
  })
})

describe('ReportFooter', () => {
  it('ends the panel with a quiet link to the report dialog', async () => {
    const report = vi.fn()
    render(<ReportFooter report={report} target={target} />)
    expect(screen.getByText('Something wrong or missing?')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Report or ask' }))
    expect(report).toHaveBeenCalledWith(target)
  })

  it('renders nothing when reporting is off', () => {
    const { container } = render(<ReportFooter report={undefined} target={target} />)
    expect(container).toBeEmptyDOMElement()
  })
})
