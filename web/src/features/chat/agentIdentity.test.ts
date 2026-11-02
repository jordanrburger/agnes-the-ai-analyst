import { describe, expect, it } from 'vitest'
import { unavailableToolsText } from './agentIdentity'

describe('unavailableToolsText', () => {
  it('warns before sending when some of a shared agent’s tools are not available to you', () => {
    expect(unavailableToolsText(1)).toBe("1 tool isn't available to you")
    expect(unavailableToolsText(3)).toBe("3 tools aren't available to you")
  })

  it('says nothing when every tool is available', () => {
    expect(unavailableToolsText(0)).toBeNull()
  })
})
