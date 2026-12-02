import { describe, expect, it } from 'vitest'
import { connectGate, connectTarget } from './redirect'

describe('connectTarget', () => {
  it('sends the connect hash to /connect', () => {
    expect(connectTarget('connect', undefined)).toBe('/connect')
    expect(connectTarget('#connect', undefined)).toBe('/connect')
  })

  it('keeps the tool', () => {
    expect(connectTarget('', 'cursor')).toBe('/connect?tool=cursor')
    expect(connectTarget('connect', 'claude-code')).toBe('/connect?tool=claude-code')
  })

  it('sends the cli hash to the terminal choice', () => {
    expect(connectTarget('cli', undefined)).toBe('/connect?tool=cli')
  })

  it('leaves the rest of /home alone', () => {
    expect(connectTarget('', undefined)).toBeNull()
    expect(connectTarget('news', undefined)).toBeNull()
  })
})

describe('connectGate', () => {
  it('sends /connect back to /home while the switch is off', () => {
    expect(connectGate(undefined)).toBe('/home#connect')
    expect(connectGate({ connect_page: false })).toBe('/home#connect')
  })

  it('lets /connect open once the switch is on', () => {
    expect(connectGate({ connect_page: true })).toBeNull()
  })
})
