import { describe, expect, it, vi } from 'vitest'
import { KEYS, type EditorApi, type PageChunk } from './api'
import { newestOf, readPinned, targetReader } from './target'

function chunk(over: Partial<PageChunk>): PageChunk {
  return {
    artifact_id: 'a1',
    page_id: 'p1',
    content: '',
    offset: 0,
    next_offset: null,
    representation: 'source_markdown',
    sha256: 'h1',
    source_type: 'markdown',
    title: 'Page',
    total_chars: 0,
    truncated: false,
    version: 3,
    ...over,
  }
}

describe('the document target', () => {
  it('reads a page through the page endpoints and keeps every version it lists', async () => {
    const api = {
      versions: vi.fn(),
      pageVersions: vi.fn().mockResolvedValue([
        { number: 2, source_type: 'markdown', title: 'Page' },
        { number: 1, source_type: 'markdown', title: 'Page' },
      ]),
    } as unknown as EditorApi
    const rows = await targetReader(api, { artifactId: 'a1', pageId: 'p1' }).liveVersions()
    expect(api.versions).not.toHaveBeenCalled()
    expect(api.pageVersions).toHaveBeenCalledWith('a1', 'p1')
    expect(newestOf(rows)?.number).toBe(2)
  })

  it('reads the home page through the artifact endpoints and keeps only live versions', async () => {
    const api = {
      versions: vi.fn().mockResolvedValue({
        data: [
          { number: 3, state: 'aborted', source_type: 'markdown' },
          { number: 2, state: 'live', source_type: 'markdown' },
        ],
      }),
      pageVersions: vi.fn(),
    } as unknown as EditorApi
    const rows = await targetReader(api, { artifactId: 'a1', pageId: null }).liveVersions()
    expect(api.pageVersions).not.toHaveBeenCalled()
    expect(rows.map((row) => row.number)).toEqual([2])
  })

  it('keys the queries by page so two pages of one artifact never share a cache entry', () => {
    expect(KEYS.newest('a1', 'p1', 0)).not.toEqual(KEYS.newest('a1', null, 0))
    expect(KEYS.newest('a1', 'p1', 0)).not.toEqual(KEYS.newest('a1', 'p2', 0))
    expect(KEYS.base('a1', 'p1', 2)).not.toEqual(KEYS.base('a1', null, 2))
    expect(KEYS.behind('a1', 'p1')).not.toEqual(KEYS.behind('a1', null))
  })

  it('asks for every chunk of a page at the one chosen version', async () => {
    const api = {
      pageChunk: vi
        .fn()
        .mockResolvedValueOnce(chunk({ content: 'ab', next_offset: 2 }))
        .mockResolvedValueOnce(chunk({ content: 'cd', offset: 2 })),
    } as unknown as EditorApi
    const text = await targetReader(api, { artifactId: 'a1', pageId: 'p1' }).text(3)
    expect(text.text).toBe('abcd')
    expect(api.pageChunk).toHaveBeenNthCalledWith(1, 'a1', 'p1', 3, 0)
    expect(api.pageChunk).toHaveBeenNthCalledWith(2, 'a1', 'p1', 3, 2)
  })
})

describe('reading a page in chunks', () => {
  it('refuses a chunk from another version', async () => {
    const fetchChunk = vi
      .fn()
      .mockResolvedValueOnce(chunk({ next_offset: 2 }))
      .mockResolvedValueOnce(chunk({ offset: 2, version: 4 }))
    await expect(readPinned(3, fetchChunk)).rejects.toThrow('changed while loading')
  })

  it('refuses a chunk whose content hash differs from the first', async () => {
    const fetchChunk = vi
      .fn()
      .mockResolvedValueOnce(chunk({ next_offset: 2 }))
      .mockResolvedValueOnce(chunk({ offset: 2, sha256: 'other' }))
    await expect(readPinned(3, fetchChunk)).rejects.toThrow('changed while loading')
  })

  it('stops when the server does not move the offset forward', async () => {
    const fetchChunk = vi.fn().mockResolvedValue(chunk({ next_offset: 0 }))
    await expect(readPinned(3, fetchChunk)).rejects.toThrow('Could not finish')
  })
})
