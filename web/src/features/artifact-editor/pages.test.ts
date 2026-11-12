import { describe, expect, it, vi } from 'vitest'
import { ApiError } from '../../api/errors'
import type { PageItem } from './api'
import {
  creationWarning,
  draftPages,
  liveSubpages,
  pageLock,
  PAGES_OFF,
  finishCreation,
  initialLock,
  revalidateLock,
  singleFlight,
  shouldRevalidateLock,
  switchDraft,
} from './pages'

function page(over: Partial<PageItem>): PageItem {
  return {
    id: 'p1',
    artifact_id: 'a1',
    title: 'Page',
    position: 0,
    source_type: 'markdown',
    head_version: 1,
    trashed_at: null,
    ...over,
  }
}

function refusal(status: number, error: string) {
  return new ApiError(error, status, [], { error, message: `${error} message` })
}

describe('switching to another page', () => {
  it('stays on the current page when the save fails', async () => {
    const open = vi.fn()
    const go = vi.fn()
    const result = await switchDraft({
      artifactId: 'a1',
      pageId: 'p1',
      settle: async () => false,
      open,
      go,
    })
    expect(result.ok).toBe(false)
    expect(open).not.toHaveBeenCalled()
    expect(go).not.toHaveBeenCalled()
  })

  it('opens the draft of the other page and moves to it after a clean save', async () => {
    const open = vi.fn().mockResolvedValue({ id: 'wc2' })
    const go = vi.fn().mockResolvedValue(undefined)
    const result = await switchDraft({
      artifactId: 'a1',
      pageId: 'p1',
      settle: async () => true,
      open,
      go,
    })
    expect(open).toHaveBeenCalledWith('a1', 'p1')
    expect(go).toHaveBeenCalledWith('wc2')
    expect(result).toEqual({ ok: true, workingCopyId: 'wc2' })
  })

  it('stays put and names artifact and page when the page is not Markdown', async () => {
    const go = vi.fn()
    const result = await switchDraft({
      artifactId: 'a1',
      pageId: 'p1',
      settle: async () => true,
      open: async () => {
        throw new ApiError('no', 409, [], {
          error: 'source_not_markdown',
          message: 'Not Markdown',
          artifact_id: 'a1',
          page_id: 'p1',
        })
      },
      go,
    })
    expect(go).not.toHaveBeenCalled()
    expect(result).toMatchObject({ ok: false, handoff: { artifactId: 'a1', pageId: 'p1' } })
  })
})

describe('a page draft whose page can no longer be changed', () => {
  it('is read-only with a reason when Pages are switched off', () => {
    const reason = pageLock({ pageId: 'p1', pages: undefined, error: refusal(404, PAGES_OFF) })
    expect(reason).toContain('switched off')
  })

  it('is read-only when the page is in the trash or gone', () => {
    expect(
      pageLock({
        pageId: 'p1',
        pages: [page({ trashed_at: '2026-01-01T00:00:00Z' })],
        error: null,
      }),
    ).toContain('trash')
    expect(pageLock({ pageId: 'p1', pages: [page({ id: 'p2' })], error: null })).toContain(
      'no longer exists',
    )
  })

  it('stays editable for a live page and for the home page', () => {
    expect(pageLock({ pageId: 'p1', pages: [page({})], error: null })).toBeNull()
    expect(pageLock({ pageId: null, pages: [], error: refusal(404, PAGES_OFF) })).toBeNull()
  })
})

describe('the page list', () => {
  it('leaves out trashed pages and the home entry', () => {
    const rows = [page({ id: 'home' }), page({ id: 'p1' }), page({ id: 'p2', trashed_at: 'x' })]
    expect(liveSubpages(rows).map((row) => row.id)).toEqual(['p1'])
  })

  it('marks the pages the person has a draft of, across list pages', async () => {
    const mine = vi
      .fn()
      .mockResolvedValueOnce({
        data: [
          { artifact_id: 'a1', page_id: 'p1', access_lost: false },
          { artifact_id: 'a2', page_id: 'p9', access_lost: false },
        ],
        has_more: true,
        next_cursor: 'c2',
      })
      .mockResolvedValueOnce({
        data: [{ artifact_id: 'a1', page_id: null, access_lost: false }],
        has_more: false,
        next_cursor: null,
      })
    const drafts = await draftPages({ mine } as never, 'a1')
    expect([...drafts].sort()).toEqual(['home', 'p1'])
  })
})

describe('creating a page', () => {
  it('warns that a dropped connection may still have created the page', () => {
    expect(creationWarning(new TypeError('Failed to fetch'))).toContain('check the page list')
    expect(creationWarning(refusal(409, 'invalid_state'))).not.toContain('check the page list')
  })
})

describe('the lock a page draft opens with', () => {
  const blocked = { code: 'finalized', message: 'This artifact is final.' }

  it('starts read-only when the working copy says it is blocked', () => {
    expect(initialLock({ page_id: 'p1', blocked })).toMatchObject({
      code: 'finalized',
      reason: 'This artifact is final.',
    })
  })

  it('starts writable for a draft that is not blocked and for the home page', () => {
    expect(initialLock({ page_id: 'p1', blocked: null })).toBeNull()
    expect(initialLock({ page_id: 'p1' })).toBeNull()
    expect(initialLock({ page_id: null, blocked })).toBeNull()
  })

  it('is never revalidated from a page list that failed to load', () => {
    const lock = { reason: 'x', code: 'invalid_state', at: 100 }
    expect(shouldRevalidateLock(lock, null, 200, true)).toBe(false)
    expect(shouldRevalidateLock(lock, null, 200, false)).toBe(true)
  })
})

describe('the server lock', () => {
  const lock = (code: string) => ({ reason: 'x', code, at: 100 })

  it('is revalidated after a newer list only for causes the list can disprove', () => {
    expect(shouldRevalidateLock(lock('invalid_state'), null, 200)).toBe(true)
    expect(shouldRevalidateLock(lock(PAGES_OFF), null, 200)).toBe(true)
    expect(shouldRevalidateLock(lock('insufficient_level'), null, 200)).toBe(false)
    expect(shouldRevalidateLock(lock('finalized'), null, 200)).toBe(false)
  })

  it('waits for a newer list that shows no page-level cause', () => {
    expect(shouldRevalidateLock(lock('invalid_state'), null, 50)).toBe(false)
    expect(shouldRevalidateLock(lock('invalid_state'), 'In the trash.', 200)).toBe(false)
    expect(shouldRevalidateLock(null, null, 200)).toBe(false)
  })
})

describe('finishing a created page', () => {
  it('records the receipt first, then refreshes the list, then opens the draft', async () => {
    const order: string[] = []
    await finishCreation({
      page: { id: 'p9' },
      record: () => order.push('record'),
      refresh: async () => {
        order.push('refresh')
      },
      open: async () => {
        order.push('open')
      },
    })
    expect(order).toEqual(['record', 'refresh', 'open'])
  })

  it('still opens the draft when the refresh fails', async () => {
    const open = vi.fn()
    await finishCreation({
      page: { id: 'p9' },
      record: () => undefined,
      refresh: () => Promise.reject(new Error('x')),
      open,
    })
    expect(open).toHaveBeenCalled()
  })
})

describe('revalidating a lock against the draft', () => {
  it('clears only on an explicit null and keeps the lock when the field is missing', async () => {
    expect(await revalidateLock(async () => ({ blocked: null }))).toEqual({ cleared: true })
    expect(await revalidateLock(async () => ({}))).toEqual({ cleared: false, blocked: null })
    const blocked = { code: 'insufficient_level', message: 'Editors only.' }
    expect(await revalidateLock(async () => ({ blocked }))).toEqual({ cleared: false, blocked })
  })
})

describe('completing a created page', () => {
  it('shares one run between callers while it is pending', async () => {
    let release: () => void = () => undefined
    const run = vi.fn(
      () =>
        new Promise<string>((resolve) => {
          release = () => resolve('done')
        }),
    )
    const once = singleFlight(run, () => 'p1')
    const first = once()
    const second = once()
    release()
    expect(await first).toBe('done')
    expect(await second).toBe('done')
    expect(run).toHaveBeenCalledTimes(1)
    const third = once()
    release()
    await third
    expect(run).toHaveBeenCalledTimes(2)
  })

  it('runs a different page separately from one still pending', async () => {
    const releases: Record<string, () => void> = {}
    const run = vi.fn(
      (id: string) =>
        new Promise<string>((resolve) => {
          releases[id] = () => resolve(id)
        }),
    )
    const once = singleFlight(run, (id) => id)
    const a = once('A')
    const b = once('B')
    releases.A?.()
    releases.B?.()
    expect(await a).toBe('A')
    expect(await b).toBe('B')
    expect(run).toHaveBeenCalledTimes(2)
  })

  it('does not open the draft when the user went elsewhere meanwhile', async () => {
    const open = vi.fn()
    await finishCreation({
      page: { id: 'p9' },
      record: () => undefined,
      refresh: async () => undefined,
      open,
      superseded: () => true,
    })
    expect(open).not.toHaveBeenCalled()
  })
})

describe('a page list without trashed pages', () => {
  it('does not lock a draft whose page it simply does not list', () => {
    expect(
      pageLock({ pageId: 'p1', pages: [page({ id: 'p2' })], error: null, withTrashed: false }),
    ).toBeNull()
    expect(
      pageLock({ pageId: 'p1', pages: [page({ id: 'p2' })], error: null, withTrashed: true }),
    ).toContain('no longer exists')
  })
})

describe('listing the drafts of an artifact', () => {
  it('follows the cursor until the list is exhausted', async () => {
    const mine = vi.fn(async (cursor?: string) => {
      const n = cursor ? Number(cursor) : 0
      return {
        data: n === 14 ? [{ artifact_id: 'a1', page_id: 'last', access_lost: false }] : [],
        has_more: n < 14,
        next_cursor: n < 14 ? String(n + 1) : null,
      }
    })
    const drafts = await draftPages({ mine } as never, 'a1')
    expect(mine).toHaveBeenCalledTimes(15)
    expect(drafts.has('last')).toBe(true)
  })
})
