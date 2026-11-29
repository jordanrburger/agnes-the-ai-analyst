import { describe, expect, it } from 'vitest'
import { firstInboxTab } from './InboxPage'

const page = (n: number) => ({ pages: [{ items: Array.from({ length: n }, (_, i) => i) }] })

describe('firstInboxTab', () => {
  it.each([
    ['waits while the needs-you total is still loading', undefined, page(3), false, null],
    [
      'opens on Needs you when something needs you, without waiting for Updates',
      2,
      undefined,
      false,
      'needs_you',
    ],
    ['waits for Updates when nothing needs you', 0, undefined, false, null],
    ['opens on Updates when nothing needs you and there are updates', 0, page(1), false, 'updates'],
    ['stays on Needs you when both are empty', 0, page(0), false, 'needs_you'],
    ['stays on Needs you when Updates failed to load', 0, undefined, true, 'needs_you'],
  ] as const)('%s', (_name, needsYou, updates, updatesFailed, expected) => {
    expect(firstInboxTab(needsYou, updates, updatesFailed)).toBe(expected)
  })

  it('opens on Needs you for an admin whose only waiting work is shared Needs fixing', () => {
    expect(firstInboxTab(0, page(1), false, 3)).toBe('needs_you')
  })
})
