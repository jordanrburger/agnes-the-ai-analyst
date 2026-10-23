import { describe, expect, it } from 'vitest'
import { firstInboxTab } from './InboxPage'

const page = (n: number) => ({ pages: [{ items: Array.from({ length: n }, (_, i) => i) }] })

describe('firstInboxTab', () => {
  it('waits while the needs-you total is still loading', () => {
    expect(firstInboxTab(undefined, page(3), false)).toBeNull()
  })

  it('opens on Needs you when something needs you, without waiting for Updates', () => {
    expect(firstInboxTab(2, undefined, false)).toBe('needs_you')
  })

  it('waits for Updates when nothing needs you', () => {
    expect(firstInboxTab(0, undefined, false)).toBeNull()
  })

  it('opens on Updates when nothing needs you and there are updates', () => {
    expect(firstInboxTab(0, page(1), false)).toBe('updates')
  })

  it('stays on Needs you when both are empty or Updates failed to load', () => {
    expect(firstInboxTab(0, page(0), false)).toBe('needs_you')
    expect(firstInboxTab(0, undefined, true)).toBe('needs_you')
  })
})
