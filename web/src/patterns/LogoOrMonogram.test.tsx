import { fireEvent, render } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import { hueFor, LogoOrMonogram, monogram, monogramInk } from './LogoOrMonogram'

const GITHUB_PIXELS = Uint8ClampedArray.from(
  Array.from({ length: 20 }, () => [0x18, 0x17, 0x17, 255]).flat(),
)

const hexToRgba = (hex: string): number[] => {
  const value = parseInt(hex.slice(1), 16)
  return [(value >> 16) & 255, (value >> 8) & 255, value & 255, 255]
}

const fakeCanvas = (mark: Uint8ClampedArray) => {
  let fill = ''
  let drewImage = false
  return {
    clearRect: () => undefined,
    fillRect: () => {
      drewImage = false
    },
    drawImage: () => {
      drewImage = true
    },
    get fillStyle() {
      return fill
    },
    set fillStyle(value: string) {
      fill = value
    },
    getImageData: () => ({
      data: drewImage
        ? mark
        : Uint8ClampedArray.from(fill.startsWith('#') ? hexToRgba(fill) : [0, 0, 0, 0]),
    }),
  }
}

const nativeGetContext = Object.getOwnPropertyDescriptor(HTMLCanvasElement.prototype, 'getContext')

afterEach(() => {
  if (nativeGetContext)
    Object.defineProperty(HTMLCanvasElement.prototype, 'getContext', nativeGetContext)
  document.documentElement.removeAttribute('style')
})

describe('LogoOrMonogram', () => {
  it('shows the logo image when a source is given', () => {
    const { container } = render(
      <LogoOrMonogram name="Linear" src="/static/icons/mcp/linear.svg" />,
    )
    expect(container.querySelector('img')).toHaveAttribute('src', '/static/icons/mcp/linear.svg')
    expect(container.querySelector('[data-logo]')).toHaveAttribute('data-logo', 'image')
  })

  it('falls back to the monogram when the logo fails to load', () => {
    const { container } = render(<LogoOrMonogram name="Linear" src="/missing.svg" />)
    const img = container.querySelector('img')
    if (!img) throw new Error('logo image not rendered')
    fireEvent.error(img)
    expect(container.querySelector('img')).toBeNull()
    expect(container.querySelector('[data-logo]')).toHaveTextContent('LI')
  })

  it('draws the monogram without a source and hides it from assistive tech', () => {
    const { container } = render(<LogoOrMonogram name="Acme Docs" />)
    const box = container.querySelector('[data-logo="monogram"]')
    expect(box).toHaveTextContent('AD')
    expect(box).toHaveAttribute('aria-hidden')
  })

  it('colours the monogram from design-system kind tokens, stable per seed', () => {
    const { container } = render(<LogoOrMonogram name="Acme" seed="acme-docs" />)
    const box = container.querySelector<HTMLElement>('[data-logo="monogram"]')
    const hue = hueFor('acme-docs')
    expect(box?.style.background).toBe(`var(--ds-kind-${hue}-soft)`)
    expect(box?.style.color).toBe(monogramInk(hue))
    expect(hueFor('acme-docs')).toBe(hue)
  })

  it('builds initials from one or two words', () => {
    expect(monogram('stripe')).toBe('ST')
    expect(monogram('  Google   Drive  ')).toBe('GD')
    expect(monogram('')).toBe('?')
  })

  it('puts every tile showing the same dark logo on the light plate once one of them measures it', () => {
    const root = document.documentElement.style
    root.setProperty('--ds-surface', '#141a30')
    root.setProperty('--ds-logo-plate-light', '#ffffff')
    root.setProperty('--ds-logo-plate-dark', '#141a30')
    const canvas = fakeCanvas(GITHUB_PIXELS)
    Object.defineProperty(HTMLCanvasElement.prototype, 'getContext', {
      configurable: true,
      value: () => canvas,
    })
    const src = '/static/icons/mcp/github.svg'
    const { container } = render(
      <>
        <LogoOrMonogram name="GitHub work" src={src} />
        <LogoOrMonogram name="GitHub personal" src={src} />
      </>,
    )
    container.querySelectorAll('img').forEach((img) => fireEvent.load(img))
    const plates = [...container.querySelectorAll('[data-logo="image"]')].map((tile) =>
      tile.getAttribute('data-logo-plate'),
    )
    expect(plates).toEqual(['light', 'light'])
  })
})
