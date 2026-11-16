import { describe, expect, it } from 'vitest'
import { computerIsStarting, usesTheBrowser } from './ComputerPane'

describe('the computer pane beside a conversation', () => {
  it('opens for the agent’s browser tools only', () => {
    expect(usesTheBrowser('mcp__browser__browser_navigate')).toBe(true)
    expect(usesTheBrowser('mcp__browser__browser_click')).toBe(true)
    expect(usesTheBrowser('Bash')).toBe(false)
    expect(usesTheBrowser('mcp__agnes__computer_fill_login')).toBe(false)
  })

  it('says the computer is starting until it is running and ready', () => {
    expect(computerIsStarting({ status: 'hibernated', ready: null })).toBe(true)
    expect(computerIsStarting({ status: 'starting', ready: null })).toBe(true)
    expect(computerIsStarting({ status: 'running', ready: false })).toBe(true)
    expect(computerIsStarting({ status: 'running', ready: true })).toBe(false)
    expect(computerIsStarting({ status: 'running', ready: null })).toBe(false)
    expect(computerIsStarting({ status: 'error', ready: null })).toBe(false)
    expect(computerIsStarting(undefined)).toBe(false)
  })
})
