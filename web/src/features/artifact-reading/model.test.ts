import { describe, expect, it } from 'vitest'
import { baseline, newComments, readSeen, whatChanged, writeSeen, type ReadingBoot } from './model'

const now = new Date('2026-10-22T12:00:00Z')
const boot: ReadingBoot = {
  id: 'a1',
  title: 'Q3 review',
  head: 3,
  viewer: 'me',
  versions: [
    {
      number: 1,
      note: 'First',
      author: 'Dana',
      author_user_id: 'dana',
      at: '2026-10-01T10:00:00Z',
    },
    {
      number: 2,
      note: 'Fixes',
      author: 'Me',
      author_user_id: 'me',
      at: '2026-10-10T10:00:00Z',
    },
    {
      number: 3,
      note: 'EMEA at Q2 rates',
      author: 'Dana',
      author_user_id: 'dana',
      at: '2026-10-20T10:00:00Z',
    },
  ],
}

describe('whatChanged', () => {
  it('lists recent versions and open comments on a first visit', () => {
    const c = whatChanged(boot, [{ status: 'open', created_at: '2026-10-21T10:00:00Z' }], null, now)
    expect(c.title).toBe('What changed lately')
    expect(c.items.map((i) => i.id)).toEqual(['v3', 'v2', 'v1', 'comments'])
    expect(c.items[0]?.text).toMatch(/^Version 3: EMEA at Q2 rates · Dana/)
    expect(c.compare).toEqual({ from: 2, to: 3 })
  })

  it('shows only what others changed since the last look', () => {
    const seen = { version: 1, at: '2026-10-05T00:00:00Z' }
    const threads = [
      {
        created_at: '2026-10-21T10:00:00Z',
        status: 'open',
        author_user_id: 'tom',
      },
      {
        created_at: '2026-10-21T10:00:00Z',
        status: 'open',
        mine: true,
        author_user_id: 'me',
      },
      {
        created_at: '2026-10-01T10:00:00Z',
        status: 'addressed',
        replies: [{ created_at: '2026-10-21T11:00:00Z', author_user_id: 'dana' }],
      },
    ]
    const c = whatChanged(boot, threads, seen, now)
    expect(c.items.map((i) => i.id)).toEqual(['v3', 'comments'])
    expect(c.items[1]?.text).toBe('2 new comments, 2 still open')
    expect(c.compare).toEqual({ from: 1, to: 3 })
    expect(c.meta).toMatch(/^Since you last looked/)
  })

  it('says nothing is new when the reader is up to date', () => {
    const c = whatChanged(boot, [], { version: 3, at: '2026-10-21T00:00:00Z' }, now)
    expect(c.items).toEqual([])
    expect(c.quiet).toMatch(/^Nothing new since you last looked/)
    expect(c.compare).toBeNull()
  })
})

describe('seen baseline', () => {
  it('prefers the newer of the server read and this browser', () => {
    const local = { version: 2, at: '2026-10-12T00:00:00Z' }
    expect(
      baseline({ ...boot, last_read: { version: 1, at: '2026-10-02T00:00:00Z' } }, local),
    ).toBe(local)
    expect(
      baseline({ ...boot, last_read: { version: 3, at: '2026-10-21T00:00:00Z' } }, local)?.version,
    ).toBe(3)
    expect(baseline(boot, null)).toBeNull()
  })

  it('round-trips through storage and ignores junk', () => {
    const store = new Map<string, string>()
    const storage = {
      getItem: (k: string) => store.get(k) ?? null,
      setItem: (k: string, v: string) => void store.set(k, v),
    }
    writeSeen('a1', { version: 3, at: '2026-10-21T00:00:00Z' }, storage)
    expect(readSeen('a1', storage)).toEqual({
      version: 3,
      at: '2026-10-21T00:00:00Z',
    })
    store.set('agnes.artifact.seen.a1', '{oops')
    expect(readSeen('a1', storage)).toBeNull()
  })

  it('does not count the reader’s own replies', () => {
    expect(
      newComments(
        [
          {
            created_at: '2026-10-01T00:00:00Z',
            replies: [{ created_at: '2026-10-21T00:00:00Z', author_user_id: 'me' }],
          },
        ],
        { version: 1, at: '2026-10-05T00:00:00Z' },
        'me',
      ),
    ).toBe(0)
  })
})
