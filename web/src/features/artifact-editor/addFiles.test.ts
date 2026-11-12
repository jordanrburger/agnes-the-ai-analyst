import { describe, expect, it, vi } from 'vitest'
import { addFiles, FILE_TYPE_ERROR, NEEDS_SAVED_DOCUMENT, type FileDeps } from './addFiles'
import type { Settled } from './pendingUpload'
import { AssetUploadError, previewUrl, uploadAsset, type AssetItem } from './assets'
import { shownSrc } from './resizableImage'

const SHA = 'a'.repeat(64)
const png = new File(['x'], 'my_chart-1.png', { type: 'image/png' })
const mp3 = new File(['x'], 'talk.mp3', { type: 'audio/mpeg' })

function deps(over: Partial<FileDeps> = {}) {
  const calls = {
    settled: [] as Settled[],
    begun: [] as string[],
    errors: [] as string[],
    stops: 0,
  }
  const value: FileDeps = {
    artifactId: 'art1',
    csrfToken: 'csrf',
    assetsOff: { current: false },
    upload: vi.fn(async () => ({ sha256: SHA, media_class: 'image' }) as AssetItem),
    prepare: vi.fn(async () => ({ src: 'data:image/png;base64,AAAA', alt: 'my chart 1' })),
    begin: (label) => {
      calls.begun.push(label)
      return `id${calls.begun.length}`
    },
    settle: (_id, settled) => calls.settled.push(settled),
    progress: () => () => {
      calls.stops += 1
    },
    fail: (text) => calls.errors.push(text),
    ...over,
  }
  return { value, calls }
}

describe('addFiles', () => {
  it('uploads an image of a saved document and writes the marker, not the bytes', async () => {
    const { value, calls } = deps()
    await addFiles([png], value)
    expect(calls.settled).toEqual([{ image: { src: `agnes-asset:${SHA}`, alt: 'my chart 1' } }])
    expect(value.prepare).not.toHaveBeenCalled()
    expect(calls.stops).toBe(1)
  })

  it('takes the description typed in the dialog', async () => {
    const { value, calls } = deps()
    await addFiles([png], value, 'Revenue by month')
    expect(calls.settled).toEqual([
      { image: { src: `agnes-asset:${SHA}`, alt: 'Revenue by month' } },
    ])
  })

  it('adds dropped audio as a link to the marker', async () => {
    const upload = vi.fn(async () => ({ sha256: SHA, media_class: 'audio' }) as AssetItem)
    const { value, calls } = deps({ upload })
    await addFiles([mp3], value)
    expect(calls.settled).toEqual([{ link: { href: `agnes-asset:${SHA}`, text: 'talk' } }])
  })

  it('inserts a link, not an image, when the server stored the file as an opaque file', async () => {
    const upload = vi.fn(async () => ({ sha256: SHA, media_class: 'file' }) as AssetItem)
    const { value, calls } = deps({ upload })
    await addFiles([png], value)
    expect(calls.settled).toEqual([{ link: { href: `agnes-asset:${SHA}`, text: 'my chart 1' } }])
  })

  it('leaves quietly when the upload is aborted because its placeholder was deleted', async () => {
    const upload = vi.fn(async () => {
      throw new AssetUploadError('The upload was cancelled.', 'aborted')
    })
    const { value, calls } = deps({ upload })
    await addFiles([png], value)
    expect(calls.settled).toEqual([null])
    expect(calls.errors).toEqual([])
  })

  it('does not upload a queued file whose placeholder was deleted while an earlier one uploaded', async () => {
    const gone = new Set<string>()
    const upload = vi.fn(async () => {
      gone.add('id2')
      return { sha256: SHA, media_class: 'image' } as AssetItem
    })
    const { value, calls } = deps({ upload, alive: (id) => !gone.has(id) })
    await addFiles([png, png], value)
    expect(upload).toHaveBeenCalledTimes(1)
    expect(calls.settled).toHaveLength(2)
    expect(calls.settled[1]).toBeNull()
    expect(calls.errors).toEqual([])
  })

  it('keeps the data URI path for a document without an artifact', async () => {
    const { value, calls } = deps({ artifactId: null })
    await addFiles([png, mp3], value)
    expect(value.upload).not.toHaveBeenCalled()
    expect(calls.settled).toEqual([
      { image: { src: 'data:image/png;base64,AAAA', alt: 'my chart 1' } },
      null,
    ])
    expect(calls.errors).toEqual([NEEDS_SAVED_DOCUMENT])
  })

  it('falls back to the data URI path once the switch is found off and stops asking', async () => {
    const upload = vi.fn(async () => {
      throw new AssetUploadError('off', 'artifact_knowledge_spaces_disabled')
    })
    const { value, calls } = deps({ upload })
    await addFiles([png, png], value)
    expect(upload).toHaveBeenCalledTimes(1)
    expect(calls.settled).toHaveLength(2)
    expect(calls.errors).toEqual([])
  })

  it('shows the error, clears the progress and leaves nothing when the upload fails', async () => {
    const upload = vi.fn(async () => {
      throw new AssetUploadError('This artifact has too many files.', 'asset_count_exceeded')
    })
    const { value, calls } = deps({ upload })
    await addFiles([png], value)
    expect(calls.errors).toEqual(['This artifact has too many files.'])
    expect(calls.settled).toEqual([null])
    expect(value.prepare).not.toHaveBeenCalled()
    expect(calls.stops).toBe(1)
  })

  it('names every accepted kind when a file is refused', async () => {
    const { value, calls } = deps()
    await addFiles([new File(['x'], 'a.pdf', { type: 'application/pdf' })], value)
    expect(calls.errors).toEqual([FILE_TYPE_ERROR])
    expect(FILE_TYPE_ERROR).toMatch(/images.*video.*audio/)
    expect(calls.begun).toEqual([])
  })
})

describe('uploadAsset', () => {
  it('reads the refusal of the server out of the answer', async () => {
    class FakeRequest {
      status = 413
      responseText = JSON.stringify({ detail: { error: 'asset_quota_exceeded', message: 'Full.' } })
      withCredentials = false
      upload: { onprogress: ((event: unknown) => void) | null } = { onprogress: null }
      onload: (() => void) | null = null
      onerror: (() => void) | null = null
      onabort: (() => void) | null = null
      headers: Record<string, string> = {}
      open = vi.fn()
      setRequestHeader = (name: string, value: string) => {
        this.headers[name] = value
      }
      send = () => this.onload?.()
    }
    const request = new FakeRequest()
    const failed = uploadAsset({
      artifactId: 'art1',
      file: png,
      csrfToken: 'csrf',
      createRequest: () => request as unknown as XMLHttpRequest,
    })
    await expect(failed).rejects.toMatchObject({ code: 'asset_quota_exceeded', message: 'Full.' })
    expect(request.open).toHaveBeenCalledWith('PUT', '/api/artifacts/art1/assets')
    expect(request.headers['X-CSRF-Token']).toBe('csrf')
    expect(request.headers['X-Filename']).toBe('my_chart-1.png')
  })
})

describe('uploadAsset cancellation', () => {
  it('aborts the request and reports a cancelled upload when its signal fires', async () => {
    const aborted = vi.fn()
    const request = {
      open: vi.fn(),
      setRequestHeader: vi.fn(),
      upload: {},
      onabort: null as (() => void) | null,
      send: vi.fn(),
      abort: () => {
        aborted()
        request.onabort?.()
      },
    }
    const controller = new AbortController()
    const pending = uploadAsset({
      artifactId: 'art1',
      file: png,
      csrfToken: 'csrf',
      signal: controller.signal,
      createRequest: () => request as unknown as XMLHttpRequest,
    })
    controller.abort()
    await expect(pending).rejects.toMatchObject({ code: 'aborted' })
    expect(aborted).toHaveBeenCalledTimes(1)
  })
})

describe('shownSrc', () => {
  it('resolves a marker through the preview address only for a saved document', () => {
    expect(shownSrc(`agnes-asset:${SHA}`, 'art1')).toBe(previewUrl('art1', SHA))
    expect(shownSrc(`agnes-asset:${SHA}`, null)).toBeNull()
    expect(shownSrc('https://example.com/x.png', 'art1')).toBeNull()
    expect(shownSrc('data:image/png;base64,AAAA', null)).toBe('data:image/png;base64,AAAA')
  })
})
