import { fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ADDRESS, OVERVIEW_V2, TX } from '../testing/fixtures'

const encoded = vi.hoisted(() => [] as string[])

vi.mock('qrcode-generator', async (importOriginal) => {
  const actual = (await importOriginal()) as { default: typeof import('qrcode-generator') }
  const factory = (...args: Parameters<typeof actual.default>) => {
    const code = actual.default(...args)
    const addData = code.addData.bind(code)
    code.addData = (data, mode) => {
      encoded.push(data)
      addData(data, mode)
    }
    return code
  }
  return { default: factory }
})
import { FundingGuidance, QR_DARK, QR_LIGHT, type FundingGuidanceProps } from './FundingGuidance'

const PROPS: FundingGuidanceProps = {
  network: OVERVIEW_V2.network,
  funds: OVERVIEW_V2.funds,
  asset: OVERVIEW_V2.asset,
  address: OVERVIEW_V2.address,
  last_deposit: OVERVIEW_V2.last_deposit,
  low_balance_threshold_usd: OVERVIEW_V2.low_balance_threshold_usd,
}

afterEach(() => {
  vi.restoreAllMocks()
  encoded.length = 0
})

describe('FundingGuidance', () => {
  it('funding guidance copies the address', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
    render(<FundingGuidance {...PROPS} />)
    expect(screen.getByText('Send USDC on Base Sepolia')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Copy address' }))
    expect(writeText).toHaveBeenCalledWith(ADDRESS)
    expect(await screen.findByText('Copied')).toBeInTheDocument()
  })

  it('warns that test funds have no value', () => {
    render(<FundingGuidance {...PROPS} />)
    expect(screen.getByText(/test network/)).toBeInTheDocument()
    expect(screen.getByText(/no real value/)).toBeInTheDocument()
  })

  it('warns that real funds sent elsewhere are lost', () => {
    render(<FundingGuidance {...PROPS} network="base" funds="real" />)
    expect(screen.getByText('Send USDC on Base')).toBeInTheDocument()
    expect(screen.getByText(/Real funds/)).toBeInTheDocument()
    expect(screen.getByText(/another network or as another token is lost/)).toBeInTheDocument()
  })

  it('shows the last deposit with its explorer link', () => {
    render(<FundingGuidance {...PROPS} />)
    expect(screen.getByText('$100.00')).toBeInTheDocument()
    expect(screen.getByText(/2026-10-01 12:00:00 UTC/)).toBeInTheDocument()
    expect(
      screen.getByRole('link', { name: /^View deposit on explorer\s?\(opens in a new tab\)$/ }),
    ).toHaveAttribute('href', `https://sepolia.basescan.org/tx/${TX}`)
  })

  it('says when no deposit is recorded', () => {
    render(<FundingGuidance {...PROPS} last_deposit={null} />)
    expect(screen.getByText('No deposit recorded yet')).toBeInTheDocument()
  })

  it('shows the low-balance threshold exactly', () => {
    render(<FundingGuidance {...PROPS} low_balance_threshold_usd="0.000001" />)
    expect(
      screen.getByText('Warns when the balance on chain falls below $0.000001'),
    ).toBeInTheDocument()
  })

  it('says when no low-balance warning is set', () => {
    render(<FundingGuidance {...PROPS} low_balance_threshold_usd={null} />)
    expect(screen.getByText('No low-balance warning is set')).toBeInTheDocument()
  })

  it('qr encodes the plain address only', () => {
    render(<FundingGuidance {...PROPS} />)
    expect(encoded).toEqual([ADDRESS])
    const qr = screen.getByRole('img', { name: `QR code of the wallet address ${ADDRESS}` })
    expect(qr.querySelector('path')?.getAttribute('d')).toMatch(/^M/)
  })

  it('qr is dark on a fixed light background in the dark theme', () => {
    document.documentElement.setAttribute('data-theme', 'dark')
    try {
      render(<FundingGuidance {...PROPS} />)
      const qr = screen.getByRole('img', { name: `QR code of the wallet address ${ADDRESS}` })
      const background = qr.querySelector('rect')
      expect(background?.getAttribute('fill')).toBe(QR_LIGHT)
      expect(background?.getAttribute('width')).toBe(qr.getAttribute('viewBox')?.split(' ')[2])
      expect(qr.querySelector('path')?.getAttribute('fill')).toBe(QR_DARK)
      expect(QR_DARK).toBe('#000000')
      expect(QR_LIGHT).toBe('#ffffff')
      expect(qr.outerHTML).not.toContain('var(')
      expect(qr.querySelector('path')?.getAttribute('d')).toMatch(/^M4 4h1/)
    } finally {
      document.documentElement.removeAttribute('data-theme')
    }
  })

  it('qr shows the network warning', () => {
    render(<FundingGuidance {...PROPS} network="base" funds="real" />)
    const figure = screen.getByRole('figure', { name: 'Scan to fund' })
    expect(figure).toHaveTextContent('Only send USDC on Base')
  })
})
