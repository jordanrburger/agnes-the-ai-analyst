import { describe, expect, it } from 'vitest'
import { notifyChanges, notifyMode } from './notify'

describe('notification mode', () => {
  it('reads the strongest mode across the person’s watches', () => {
    expect(notifyMode([])).toBeNull()
    expect(notifyMode([{ events: ['comment'] }, { events: ['version'] }])).toBe('every')
    expect(notifyMode([{ events: ['comment'] }])).toBe('comments')
    expect(notifyMode([{ events: ['version'] }])).toBe('versions')
    expect(notifyMode([{ events: ['read'] }])).toBe('custom')
  })
})

describe('switching what you follow', () => {
  const watches = [
    { id: 'w1', channel_id: 'c1', events: ['version', 'read', 'expiry'] },
    { id: 'w2', channel_id: 'c1', events: ['comment'] },
    { id: 'w3', channel_id: null, events: ['version'] },
    { id: 'w4', channel_id: 'c2', events: ['comment'] },
  ]

  it('swaps only versions and comments, keeps other events, one change per channel', () => {
    expect(notifyChanges(watches, 'comments')).toEqual([
      {
        id: 'w1',
        channel: 'c1',
        from: ['version', 'read', 'expiry'],
        to: ['read', 'expiry', 'comment'],
      },
    ])
  })

  it('turns off by dropping versions and comments, removing a watch only when nothing is left', () => {
    expect(notifyChanges(watches, 'off')).toEqual([
      { id: 'w1', channel: 'c1', from: ['version', 'read', 'expiry'], to: ['read', 'expiry'] },
      { id: 'w4', channel: 'c2', from: ['comment'], to: [] },
    ])
  })
})
