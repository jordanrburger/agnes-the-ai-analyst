import { fireEvent, render } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { hueFor, LogoOrMonogram, monogram, monogramInk } from './LogoOrMonogram'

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
})
