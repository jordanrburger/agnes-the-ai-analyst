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
  vi.unstubAllGlobals()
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
  function recording(root: HTMLElement) {
    const seen: { height?: number; verdicts: Record<string, boolean> } = { verdicts: {} }
    const render: CoverRender = (_node, options) => {
      seen.height = options.height
      root.querySelectorAll('[id]').forEach((el) => {
        seen.verdicts[el.id] = options.filter?.(el) ?? true
      })
      return Promise.resolve(document.createElement('canvas'))
    }
    return { seen, render }
  }

  it('stops at the first page break in slides mode', async () => {
    const root = page('<p id="a">One</p><hr id="h"><p id="b">Two</p>', { a: 10, h: 120, b: 160 })
    const { seen, render } = recording(root)
    await captureCover({ root, mode: 'slides', isClean: clean, render })
    expect(seen.height).toBe(120)
    expect(seen.verdicts).toEqual({ a: true, h: false, b: false })
  })

  it('captures a document that is only an image', async () => {
    const root = page('<img id="a" alt="" src="data:image/gif;base64,R0lGODlhAQABAAAAACw=">')
    const render = vi.fn<CoverRender>(() => Promise.resolve(document.createElement('canvas')))
    await captureCover({ root, mode: 'document', isClean: clean, render })
    expect(render).toHaveBeenCalledTimes(1)
  })

  it('prunes what is below the crop before counting nodes', async () => {
    const below = Array.from({ length: 5000 }, (_, i) => `<p id="b${i}">x</p>`).join('')
    const tops: Record<string, number> = { a: 10, z: 20 }
    for (let i = 0; i < 5000; i += 1) tops[`b${i}`] = 5000
    const root = page(`<p id="a">Top</p>${below}<p id="z">Also top</p>`, tops)
    const { seen, render } = recording(root)
    await captureCover({ root, mode: 'document', isClean: clean, render })
    expect(seen.verdicts.a).toBe(true)
    expect(seen.verdicts.z).toBe(true)
    expect(seen.verdicts.b4999).toBe(false)
  })
})

describe('captureCover fonts', () => {
  it('embeds the latin and latin-ext faces of a family in use', async () => {
    const fetched: string[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        fetched.push(url)
        return Promise.resolve({ ok: true, arrayBuffer: () => Promise.resolve(new ArrayBuffer(8)) })
      }),
    )
    const root = page('<p id="a">Hello</p>')
    root.style.fontFamily = '"Inter", sans-serif'
    let cssText = ''
    const render: CoverRender = (_node, options) => {
      cssText = options.font ? (options.font.cssText ?? '') : ''
      return Promise.resolve(document.createElement('canvas'))
    }
    await captureCover({ root, mode: 'document', isClean: clean, render })
    expect(fetched.some((url) => url.endsWith('-latin.woff2'))).toBe(true)
    expect(fetched.some((url) => url.endsWith('-latin-ext.woff2'))).toBe(true)
    expect(cssText.match(/@font-face/g)).toHaveLength(2)
    expect(cssText).toContain('data:font/woff2;base64,')
  })
})

describe('captureCover italic fonts', () => {
  async function embedded(html: string): Promise<{ fetched: string[]; cssText: string }> {
    const fetched: string[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        fetched.push(url)
        return Promise.resolve({ ok: true, arrayBuffer: () => Promise.resolve(new ArrayBuffer(8)) })
      }),
    )
    const root = page(html)
    root.style.fontFamily = '"Source Serif 4", serif'
    let cssText = ''
    const render: CoverRender = (_node, options) => {
      cssText = options.font ? (options.font.cssText ?? '') : ''
      return Promise.resolve(document.createElement('canvas'))
    }
    await captureCover({ root, mode: 'document', isClean: clean, render })
    return { fetched, cssText }
  }

  it('embeds the italic faces when the crop has emphasised text', async () => {
    const { fetched, cssText } = await embedded('<p id="a">Plain <em id="e">slanted</em></p>')
    expect(fetched.some((url) => url.includes('italic') && url.endsWith('-latin.woff2'))).toBe(true)
    expect(fetched.some((url) => url.includes('italic') && url.endsWith('-latin-ext.woff2'))).toBe(
      true,
    )
    expect(cssText).toContain('font-style:italic')
  })

  it('leaves the italic faces out when nothing is emphasised', async () => {
    const { fetched } = await embedded('<p id="a">Plain only</p>')
    expect(fetched.some((url) => url.includes('italic'))).toBe(false)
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
