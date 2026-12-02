import { describe, expect, it } from 'vitest'
import { usesTheBrowser } from './ComputerPane'

describe('the computer pane beside a conversation', () => {
  it('opens for the agent’s browser tools only', () => {
    expect(usesTheBrowser('mcp__browser__browser_navigate')).toBe(true)
    expect(usesTheBrowser('mcp__browser__browser_click')).toBe(true)
    expect(usesTheBrowser('Bash')).toBe(false)
    expect(usesTheBrowser('mcp__agnes__computer_fill_login')).toBe(false)
  })
})
