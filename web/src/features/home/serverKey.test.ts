import { describe, expect, it } from 'vitest'
import { codexServerKey, serverKey, verifyQuestion } from './serverKey'

describe('serverKey', () => {
  it('slugs the brand', () => {
    expect(serverKey('Cuesta IQ')).toBe('cuesta-iq')
    expect(serverKey('  Foundry  AI! ')).toBe('foundry-ai')
  })

  it('drops accents', () => {
    expect(serverKey('Café Données')).toBe('cafe-donnees')
  })

  it('falls back to agnes when nothing usable is left', () => {
    expect(serverKey('')).toBe('agnes')
    expect(serverKey('!!!')).toBe('agnes')
  })

  it('names the Codex server with underscores', () => {
    expect(codexServerKey('Cuesta IQ')).toBe('cuesta_iq_server')
    expect(codexServerKey('Agnes')).toBe('agnes_server')
  })
})

describe('verifyQuestion', () => {
  it('names the brand', () => {
    expect(verifyQuestion('Cuesta IQ')).toBe('Using Cuesta IQ, what can you see for me?')
  })
})
