import { afterEach, describe, expect, it, vi } from 'vitest'
import { sessionFetch } from '../../api/sessionExpiry'
import { capabilitiesApi, MINE_PAGE } from './capabilitiesApi'

vi.mock('../../api/sessionExpiry', () => ({ sessionFetch: vi.fn() }))

const fetchMock = vi.mocked(sessionFetch)

function capability(index: number) {
  return { id: `cap-${index}`, name: `Capability ${index}`, state: 'declared' }
}

function page(from: number, count: number, next: string | null, total: number) {
  return new Response(
    JSON.stringify({
      data: Array.from({ length: count }, (_, i) => capability(from + i)),
      has_more: next !== null,
      next_cursor: next,
      total,
    }),
    { status: 200, headers: { 'Content-Type': 'application/json' } },
  )
}

afterEach(() => fetchMock.mockReset())

describe('capabilitiesApi.mine', () => {
  it('follows the cursor past the first page, so an older capability or proposal is still found', async () => {
    fetchMock
      .mockResolvedValueOnce(page(0, MINE_PAGE, 'c200', MINE_PAGE + 1))
      .mockResolvedValueOnce(page(MINE_PAGE, 1, null, MINE_PAGE + 1))
    const mine = await capabilitiesApi.mine()
    expect(mine.data).toHaveLength(MINE_PAGE + 1)
    expect(mine.data.some((entry) => entry.id === `cap-${MINE_PAGE}`)).toBe(true)
    expect(mine.has_more).toBe(false)
    expect(String(fetchMock.mock.calls[1]?.[0])).toContain('cursor=c200')
  })
})
