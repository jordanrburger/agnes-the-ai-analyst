import { describe, expect, it, vi } from 'vitest'
import { addFiles, NEEDS_SAVED_DOCUMENT, type FileDeps } from './addFiles'
import { AssetUploadError, previewUrl, uploadAsset, type AssetItem } from './assets'
import { shownSrc } from './resizableImage'

const SHA = 'a'.repeat(64)
const png = new File(['x'], 'my_chart-1.png', { type: 'image/png' })
const mp3 = new File(['x'], 'talk.mp3', { type: 'audio/mpeg' })

function deps(over: Partial<FileDeps> = {}) {
  const calls = {
    images: [] as { src: string; alt: string }[],
    links: [] as { href: string; text: string }[],
    errors: [] as string[],
    stops: 0,
  }
  const value: FileDeps = {
    artifactId: 'art1',
    csrfToken: 'csrf',
    assetsOff: { current: false },
    upload: vi.fn(async () => ({ sha256: SHA }) as AssetItem),
    prepare: vi.fn(async () => ({ src: 'data:image/png;base64,AAAA', alt: 'my chart 1' })),
    insertImage: (image) => calls.images.push(image),
    insertLink: (link) => calls.links.push(link),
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
    expect(calls.images).toEqual([{ src: `agnes-asset:${SHA}`, alt: 'my chart 1' }])
    expect(value.prepare).not.toHaveBeenCalled()
    expect(calls.stops).toBe(1)
  })

  it('adds dropped audio as a link to the marker', async () => {
    const { value, calls } = deps()
    await addFiles([mp3], value)
    expect(calls.links).toEqual([{ href: `agnes-asset:${SHA}`, text: 'talk' }])
  })

  it('keeps the data URI path for a document without an artifact', async () => {
    const { value, calls } = deps({ artifactId: null })
    await addFiles([png, mp3], value)
    expect(value.upload).not.toHaveBeenCalled()
    expect(calls.images).toEqual([{ src: 'data:image/png;base64,AAAA', alt: 'my chart 1' }])
    expect(calls.errors).toEqual([NEEDS_SAVED_DOCUMENT])
  })

  it('falls back to the data URI path once the switch is found off and stops asking', async () => {
    const upload = vi.fn(async () => {
      throw new AssetUploadError('off', 'artifact_knowledge_spaces_disabled')
    })
    const { value, calls } = deps({ upload })
    await addFiles([png, png], value)
    expect(upload).toHaveBeenCalledTimes(1)
    expect(calls.images).toHaveLength(2)
    expect(calls.images.every((image) => image.src.startsWith('data:'))).toBe(true)
    expect(calls.errors).toEqual([])
  })

  it('shows the error and inserts nothing when the upload fails', async () => {
    const upload = vi.fn(async () => {
      throw new AssetUploadError('This artifact has too many files.', 'asset_count_exceeded')
    })
    const { value, calls } = deps({ upload })
    await addFiles([png], value)
    expect(calls.errors).toEqual(['This artifact has too many files.'])
    expect(calls.images).toEqual([])
    expect(value.prepare).not.toHaveBeenCalled()
    expect(calls.stops).toBe(1)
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

describe('shownSrc', () => {
  it('resolves a marker through the preview address only for a saved document', () => {
    expect(shownSrc(`agnes-asset:${SHA}`, 'art1')).toBe(previewUrl('art1', SHA))
    expect(shownSrc(`agnes-asset:${SHA}`, null)).toBeNull()
    expect(shownSrc('https://example.com/x.png', 'art1')).toBeNull()
    expect(shownSrc('data:image/png;base64,AAAA', null)).toBe('data:image/png;base64,AAAA')
  })
})
