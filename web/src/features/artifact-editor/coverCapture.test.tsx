import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '../../api/errors'
import { Editor } from '@tiptap/core'
import { showEdit } from './assistant/editPreview'
import { editorExtensions } from './extensions'
import {
  COVER_FLOW_WIDTH,
  captureCover,
  coverBlocked,
  publishWithCover,
  type CoverRender,
} from './coverCapture'

function rect(top: number, width: number, height: number): DOMRect {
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

function number(el: Element, name: string, fallback: number): number {
  const value = el.getAttribute(name)
  return value === null ? fallback : Number(value)
}

function page(html: string, tops: Record<string, number> = {}): HTMLElement {
  const root = document.createElement('div')
  root.innerHTML = html
  document.body.appendChild(root)
  root.getBoundingClientRect = () => rect(0, 720, 2000)
  root.querySelectorAll<HTMLElement>('[id]').forEach((el) => {
    el.setAttribute('data-top', String(tops[el.id] ?? 0))
  })
  baseline = new Set(document.body.querySelectorAll('*'))
  return root
}

const clean = () => true

let baseline = new Set<Element>()

function leftover(): number {
  return [...document.body.querySelectorAll('*')].filter((el) => !baseline.has(el)).length
}

function stubCanvas(): void {
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({
    fillStyle: '',
    fillRect: () => undefined,
    drawImage: () => undefined,
  } as unknown as CanvasRenderingContext2D)
  vi.spyOn(HTMLCanvasElement.prototype, 'toDataURL').mockReturnValue('data:image/jpeg;base64,AAAA')
}

beforeEach(() => {
  vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(function (this: Element) {
    return rect(
      number(this, 'data-top', 0),
      number(this, 'data-width', COVER_FLOW_WIDTH),
      number(this, 'data-height', 40),
    )
  })
})

afterEach(() => {
  vi.restoreAllMocks()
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

  it('uses the narrow layout to decide whether an opaque block is in the crop', async () => {
    const inside = page('<p id="a">Hello</p><pre id="o" data-opaque="html">x</pre>', { o: 260 })
    const render = vi.fn<CoverRender>(() => Promise.resolve(document.createElement('canvas')))
    expect(
      await captureCover({ root: inside, mode: 'document', isClean: clean, render }),
    ).toBeNull()
    expect(render).not.toHaveBeenCalled()
    document.body.innerHTML = ''
    const outside = page('<p id="a">Hello</p><pre id="o" data-opaque="html">x</pre>', { o: 300 })
    await captureCover({ root: outside, mode: 'document', isClean: clean, render })
    expect(render).toHaveBeenCalledTimes(1)
  })

  it('skips the cover when a table cannot fit the narrow layout', async () => {
    const root = page('<table id="t" data-width="900"><tr><td>wide</td></tr></table>')
    const render = vi.fn<CoverRender>(() => Promise.resolve(document.createElement('canvas')))
    expect(await captureCover({ root, mode: 'document', isClean: clean, render })).toBeNull()
    expect(render).not.toHaveBeenCalled()
    expect(leftover()).toBe(0)
  })

  it('skips the cover for a table with too many columns, without any measured widths', async () => {
    const cells = Array.from({ length: 10 }, (_, i) => `<td>c${i}</td>`).join('')
    const root = page(`<table id="t"><tr>${cells}</tr></table>`)
    const render = vi.fn<CoverRender>(() => Promise.resolve(document.createElement('canvas')))
    expect(await captureCover({ root, mode: 'document', isClean: clean, render })).toBeNull()
    expect(render).not.toHaveBeenCalled()
    const few = page('<table id="t"><tr><td>a</td><td>b</td><td>c</td></tr></table>')
    await captureCover({ root: few, mode: 'document', isClean: clean, render })
    expect(render).toHaveBeenCalledTimes(1)
  })

  it('does not clone a document with too many elements', async () => {
    const root = page(`<p id="a">${'<b>x</b>'.repeat(20001)}</p>`)
    const render = vi.fn<CoverRender>(() => Promise.resolve(document.createElement('canvas')))
    expect(await captureCover({ root, mode: 'document', isClean: clean, render })).toBeNull()
    expect(render).not.toHaveBeenCalled()
    expect(leftover()).toBe(0)
  })

  it('removes the capture host when the renderer throws', async () => {
    const root = page('<p id="a">Hello</p>')
    const render: CoverRender = () => Promise.reject(new Error('boom'))
    await captureCover({ root, mode: 'document', isClean: clean, render })
    expect(leftover()).toBe(0)
  })

  it('removes the capture host when the time budget runs out', async () => {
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
    await pending
    expect(leftover()).toBe(0)
  })

  it('produces a cover for a document holding an over-wide image', async () => {
    stubCanvas()
    const root = page(
      '<p id="a">Text</p><img id="i" alt="" width="900" height="300" style="width:900px" src="data:image/gif;base64,R0lGODlhAQABAAAAACw=">',
    )
    const render: CoverRender = () => Promise.resolve(document.createElement('canvas'))
    expect(await captureCover({ root, mode: 'document', isClean: clean, render })).toBe(
      'data:image/jpeg;base64,AAAA',
    )
    expect(leftover()).toBe(0)
  })

  it('leaves the live editor untouched and nothing behind', async () => {
    const root = page(
      '<p id="a">Hello</p><img id="i" alt="" width="900" src="https://example.test/x.png">',
    )
    root.style.fontFamily = 'serif'
    const before = root.outerHTML
    const render: CoverRender = () => Promise.resolve(document.createElement('canvas'))
    await captureCover({ root, mode: 'document', isClean: clean, render })
    expect(root.outerHTML).toBe(before)
    expect(leftover()).toBe(0)
  })

  it('captures past a diagram picture that decoded and refuses one that did not', async () => {
    stubCanvas()
    const html =
      '<p id="a">Hello</p><div id="d" data-agnes-diagram="1"><img alt="x" src="data:image/svg+xml;charset=utf-8,x"></div>'
    const render: CoverRender = () => Promise.resolve(document.createElement('canvas'))
    const decoded = page(html, { d: 100 })
    vi.spyOn(HTMLImageElement.prototype, 'complete', 'get').mockReturnValue(true)
    vi.spyOn(HTMLImageElement.prototype, 'naturalWidth', 'get').mockReturnValue(760)
    HTMLImageElement.prototype.decode = () => Promise.resolve()
    const render1 = vi.fn(render)
    await captureCover({ root: decoded, mode: 'document', isClean: clean, render: render1 })
    expect(render1).toHaveBeenCalled()
    vi.spyOn(HTMLImageElement.prototype, 'naturalWidth', 'get').mockReturnValue(0)
    const broken = page(html, { d: 100 })
    const render2 = vi.fn(render)
    expect(
      await captureCover({ root: broken, mode: 'document', isClean: clean, render: render2 }),
    ).toBeNull()
    expect(render2).not.toHaveBeenCalled()
  })

  it('does not capture when the document changed during the capture', async () => {
    const root = page('<p id="a">Hello</p>')
    stubCanvas()
    let calls = 0
    const render: CoverRender = () => Promise.resolve(document.createElement('canvas'))
    expect(await captureCover({ root, mode: 'document', isClean: clean, render })).toBe(
      'data:image/jpeg;base64,AAAA',
    )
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

describe('coverBlocked', () => {
  it('blocks the cover while an unaccepted edit preview marks the document', () => {
    const editor = new Editor({
      extensions: editorExtensions(),
      content: 'One\n\nTwo\n',
      contentType: 'markdown',
    })
    try {
      expect(coverBlocked(editor)).toBe(false)
      showEdit(editor, [{ kind: 'delete', index: 1 }], [])
      expect(coverBlocked(editor)).toBe(true)
    } finally {
      editor.destroy()
    }
  })
})
