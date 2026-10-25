import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '../../api/errors'
import { captureCover, publishWithCover, type CoverRender } from './coverCapture'

function rect(top: number, width = 720, height = 40): DOMRect {
  return {
    top,
    left: 0,
    right: width,
    bottom: top + height,
    width,
    height,
    x: 0,
    y: top,
    toJSON: () => ({}),
  } as DOMRect
}

function page(html: string, tops: Record<string, number> = {}): HTMLElement {
  const root = document.createElement('div')
  root.innerHTML = html
  document.body.appendChild(root)
  root.getBoundingClientRect = () => rect(0, 720, 2000)
  root.querySelectorAll<HTMLElement>('[id]').forEach((el) => {
    el.getBoundingClientRect = () => rect(tops[el.id] ?? 0)
  })
  return root
}

const clean = () => true

afterEach(() => {
  document.body.innerHTML = ''
  vi.useRealTimers()
})

describe('captureCover', () => {
  it('sends nothing when the renderer throws', async () => {
    const root = page('<p id="a">Hello</p>')
    const render: CoverRender = () => Promise.reject(new Error('boom'))
    expect(await captureCover({ root, mode: 'document', isClean: clean, render })).toBeNull()
  })

  it('gives up after the time budget and discards a late result', async () => {
    vi.useFakeTimers()
    const root = page('<p id="a">Hello</p>')
    const render: CoverRender = () => new Promise(() => undefined)
    const pending = captureCover({
      root,
      mode: 'document',
      isClean: clean,
      render,
      timeoutMs: 3000,
    })
    await vi.advanceTimersByTimeAsync(3001)
    expect(await pending).toBeNull()
  })

  it('does not capture when an opaque block reaches into the crop', async () => {
    const root = page('<p id="a">Hello</p><pre id="o" data-opaque="html">&lt;b&gt;</pre>', {
      o: 100,
    })
    const render = vi.fn<CoverRender>()
    expect(await captureCover({ root, mode: 'document', isClean: clean, render })).toBeNull()
    expect(render).not.toHaveBeenCalled()
  })

  it('does not capture when the document changed during the capture', async () => {
    const root = page('<p id="a">Hello</p>')
    let calls = 0
    const render: CoverRender = () => Promise.resolve(document.createElement('canvas'))
    expect(
      await captureCover({
        root,
        mode: 'document',
        isClean: () => ++calls < 2,
        render,
      }),
    ).toBeNull()
  })
})

describe('captureCover crop', () => {
  function recording() {
    const seen: { options?: Parameters<CoverRender>[1] } = {}
    const render: CoverRender = (node, options) => {
      seen.options = options
      return Promise.resolve(document.createElement('canvas'))
    }
    return { seen, render }
  }

  it('stops at the first page break in slides mode', async () => {
    const root = page('<p id="a">One</p><hr id="h"><p id="b">Two</p>', { a: 10, h: 120, b: 160 })
    const { seen, render } = recording()
    await captureCover({ root, mode: 'slides', isClean: clean, render })
    expect(seen.options?.height).toBe(120)
    const filter = seen.options?.filter
    expect(filter?.(root.querySelector('#a') as Element)).toBe(true)
    expect(filter?.(root.querySelector('#h') as Element)).toBe(false)
    expect(filter?.(root.querySelector('#b') as Element)).toBe(false)
  })

  it('captures a document that is only an image', async () => {
    const root = page('<img id="a" alt="" src="data:image/gif;base64,R0lGODlhAQABAAAAACw=">')
    const { render } = recording()
    const spy = vi.fn(render)
    await captureCover({ root, mode: 'document', isClean: clean, render: spy })
    expect(spy).toHaveBeenCalledTimes(1)
  })

  it('prunes what is below the crop before counting nodes', async () => {
    const below = Array.from({ length: 5000 }, (_, i) => `<p id="b${i}">x</p>`).join('')
    const tops: Record<string, number> = { a: 10 }
    for (let i = 0; i < 5000; i += 1) tops[`b${i}`] = 5000
    const root = page(`<p id="a">Top</p>${below}`, tops)
    const { seen, render } = recording()
    await captureCover({ root, mode: 'document', isClean: clean, render })
    const filter = seen.options?.filter
    root.querySelectorAll('[id^="b"]').forEach((el) => filter?.(el))
    expect(filter?.(root.querySelector('#a') as Element)).toBe(true)
  })
})

describe('publishWithCover', () => {
  const body = { revision: 3 }

  it('publishes without a snapshot when the capture gives nothing', async () => {
    const publish = vi.fn().mockResolvedValue({ version: 1 })
    await publishWithCover(publish, body, () => Promise.resolve(null))
    expect(publish).toHaveBeenCalledTimes(1)
    expect(publish).toHaveBeenCalledWith(body)
  })

  it('publishes without a snapshot when the capture rejects', async () => {
    const publish = vi.fn().mockResolvedValue({ version: 1 })
    await publishWithCover(publish, body, () => Promise.reject(new Error('boom')))
    expect(publish).toHaveBeenCalledTimes(1)
    expect(publish.mock.calls[0]?.[0]).not.toHaveProperty('snapshot_cover')
  })

  it('retries once without the snapshot after a 413', async () => {
    const publish = vi
      .fn()
      .mockRejectedValueOnce(new ApiError('too large', 413))
      .mockResolvedValueOnce({ version: 1 })
    const result = await publishWithCover(publish, body, () =>
      Promise.resolve('data:image/jpeg;base64,AA'),
    )
    expect(result).toEqual({ version: 1 })
    expect(publish).toHaveBeenCalledTimes(2)
    expect(publish.mock.calls[0]?.[0]).toHaveProperty('snapshot_cover')
    expect(publish.mock.calls[1]?.[0]).toEqual(body)
  })

  it('does not retry other failures', async () => {
    const publish = vi.fn().mockRejectedValue(new ApiError('conflict', 409))
    await expect(
      publishWithCover(publish, body, () => Promise.resolve('data:image/jpeg;base64,AA')),
    ).rejects.toBeInstanceOf(ApiError)
    expect(publish).toHaveBeenCalledTimes(1)
  })
})
