import { describe, expect, it } from 'vitest'
import { serverKey } from './serverKey'

describe('serverKey', () => {
  it('slugs the brand', () => {
    expect(serverKey('Acme IQ')).toBe('acme-iq')
    expect(serverKey('  Foundry  AI! ')).toBe('foundry-ai')
  })

  it('drops accents', () => {
    expect(serverKey('Café Données')).toBe('cafe-donnees')
  })

  it('falls back to agnes when nothing usable is left', () => {
    expect(serverKey('')).toBe('agnes')
    expect(serverKey('!!!')).toBe('agnes')
  })

  it('caps the key at 20 characters without a trailing hyphen', () => {
    expect(serverKey('Acme Insights Platform Plus')).toBe('acme-insights-platfo')
    expect(serverKey('Acme Insights Platf Zeta')).toBe('acme-insights-platf')
  })
})
