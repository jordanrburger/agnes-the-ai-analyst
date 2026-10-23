import { describe, expect, it } from 'vitest'
import type { SessionFile } from './api'
import {
  deliverablesFirst,
  asPreviewTarget,
  downloadHref,
  deliveryOf,
  previewHref,
  fileDetail,
  knownFrom,
  newestDeck,
  withoutHelperScripts,
} from './sessionFiles'

const file = (path: string, size = 10, modified_at: string | null = null): SessionFile => ({
  name: path.split('/').pop() ?? path,
  path,
  size_bytes: size,
  modified_at,
})

describe('deliveryOf', () => {
  it('reports new deliverables and re-saved decks, never scratch files', () => {
    const before = knownFrom([file('outputs/old.pptx', 10), file('outputs/keep.docx', 5)])
    const after = [
      file('outputs/old.pptx', 20),
      file('outputs/keep.docx', 5),
      file('outputs/new.html'),
      file('scratch/tmp.txt'),
    ]
    const delivery = deliveryOf(before, after)
    expect(delivery.fresh.map((f) => f.path)).toEqual(['outputs/new.html'])
    expect(delivery.rewritten.map((f) => f.path)).toEqual(['outputs/old.pptx'])
    expect(newestDeck(delivery)?.path).toBe('outputs/old.pptx')
  })
})

describe('listing helpers', () => {
  it('puts deliverables first', () => {
    const ordered = deliverablesFirst([file('a.txt'), file('outputs/b.txt')])
    expect(ordered.map((f) => f.path)).toEqual(['outputs/b.txt', 'a.txt'])
  })

  it('drops helper scripts unless nothing else is left', () => {
    expect(withoutHelperScripts([file('outputs/r.py'), file('outputs/r.pdf')])).toHaveLength(1)
    expect(withoutHelperScripts([file('outputs/r.py')])).toHaveLength(1)
  })

  it('leaves the default outputs folder out of the detail line', () => {
    expect(fileDetail(file('outputs/a.docx', 2048))).not.toContain('outputs/')
    expect(fileDetail(file('outputs/sub/a.docx', 2048))).toContain('outputs/sub/')
  })
})

describe('asPreviewTarget', () => {
  const detail = (previewUrl: string) => ({ previewUrl, filename: 'a.txt' })

  it("accepts only this chat's file preview path", () => {
    expect(asPreviewTarget('c1', detail(previewHref('c1', 'outputs/a.txt')))).not.toBeNull()
    expect(asPreviewTarget('c1', detail(previewHref('c2', 'outputs/a.txt')))).toBeNull()
    expect(
      asPreviewTarget('c1', detail('https://evil.example/api/chat/sessions/c1/files/preview')),
    ).toBeNull()
    expect(
      asPreviewTarget('c1', detail('//evil.example/api/chat/sessions/c1/files/preview')),
    ).toBeNull()
    expect(asPreviewTarget('c1', detail('/api/admin/users'))).toBeNull()
    expect(asPreviewTarget(null, detail(previewHref('c1', 'a.txt')))).toBeNull()
  })

  it("keeps a download link only when it is this chat's file download path", () => {
    const preview = previewHref('c1', 'outputs/a.txt')
    const withDownload = (downloadHref: string) =>
      asPreviewTarget('c1', { previewUrl: preview, filename: 'a.txt', downloadHref })
    expect(withDownload(downloadHref('c1', 'outputs/a.txt'))?.downloadHref).toBeDefined()
    expect(withDownload('https://evil.example/x')?.downloadHref).toBeUndefined()
    expect(withDownload(downloadHref('c2', 'outputs/a.txt'))?.downloadHref).toBeUndefined()
  })
})
