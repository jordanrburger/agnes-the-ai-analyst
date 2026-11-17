import { describe, expect, it, vi } from 'vitest'
import { documentHash } from './arrival'
import { embedSrc } from './embed'

function fakeApi(codes: Record<string, string>) {
  const POST = vi.fn().mockResolvedValue({ data: { codes, expires_in: 120 }, error: undefined })
  return { api: { POST } as never, POST }
}

const artifact = { id: 'a1', url: 'http://reader.example.com/p/s1/' }

describe('embedSrc', () => {
  it('reads a Page through its own embed with a view code bound to the Page', async () => {
    const { api, POST } = fakeApi({ '3': 'code' })
    const src = await embedSrc(api, artifact, 3, 2, { reading: true, pageId: 'ap_1' })
    expect(POST.mock.calls[0]![1].body).toEqual({
      versions: [3],
      page_id: 'ap_1',
      purpose: 'view',
    })
    expect(src).toBe('http://reader.example.com/p/s1/pages/ap_1/v/3/embed?c=code&view=1')
  })

  it('keeps a plain code for a Page shown outside reading', async () => {
    const { api, POST } = fakeApi({ '3': 'code' })
    const src = await embedSrc(api, artifact, 3, null, { pageId: 'ap_1' })
    expect(POST.mock.calls[0]![1].body).toEqual({ versions: [3], page_id: 'ap_1' })
    expect(src).toBe('http://reader.example.com/p/s1/pages/ap_1/v/3/embed?c=code')
  })

  it('keeps the reading embed for the home page', async () => {
    const { api, POST } = fakeApi({ '2': 'code' })
    const src = await embedSrc(api, artifact, 2, 1, { reading: true })
    expect(POST.mock.calls[0]![1].body).toEqual({ versions: [2], purpose: 'view' })
    expect(src).toBe('http://reader.example.com/p/s1/v/2/embed?c=code&view=1&vs=1')
  })

  it('carries a section link into the reading embed', async () => {
    const { api } = fakeApi({ '2': 'code' })
    const src = await embedSrc(api, artifact, 2, null, { reading: true, hash: '#totals' })
    expect(src).toBe('http://reader.example.com/p/s1/v/2/embed?c=code&view=1#totals')
  })

  it('carries a passage link into the reading embed of a version and a Page', async () => {
    const hash = documentHash('#tab=2&agnes-passage=%7B%22exact%22%3A%22Costs%22%7D')
    const { api } = fakeApi({ '2': 'code' })
    expect(await embedSrc(api, artifact, 2, null, { reading: true, hash })).toBe(
      'http://reader.example.com/p/s1/v/2/embed?c=code&view=1#tab=2&agnes-passage=%7B%22exact%22%3A%22Costs%22%7D',
    )
    expect(await embedSrc(api, artifact, 2, null, { reading: true, pageId: 'ap_1', hash })).toBe(
      'http://reader.example.com/p/s1/pages/ap_1/v/2/embed?c=code&view=1#tab=2&agnes-passage=%7B%22exact%22%3A%22Costs%22%7D',
    )
    expect(
      await embedSrc(api, artifact, 2, null, {
        reading: true,
        hash: documentHash('#agnes-passage=<x>'),
      }),
    ).toBe('http://reader.example.com/p/s1/v/2/embed?c=code&view=1')
  })
})
