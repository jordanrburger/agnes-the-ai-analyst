import { render } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import type { ArtifactRowData } from '../artifacts-preview/types'
import { ArtifactPreview, coverImageUrl, type CoverFields } from './ArtifactPreview'
import type { FiltersApi } from './api'

function row(cover: CoverFields): ArtifactRowData {
  return {
    id: 'a1',
    title: 'Quarterly review',
    url: 'https://artifacts.example.com/a/a1',
    status: 'final',
    head_version: 2,
    ...cover,
  } as unknown as ArtifactRowData
}

const api = { embedCode: () => new Promise(() => {}) } as unknown as FiltersApi

describe('artifact card preview', () => {
  it('shows the cover image for an author cover instead of the live frame', () => {
    const { container } = render(
      <ArtifactPreview
        row={row({ cover_source: 'author', cover_url: '/api/artifacts/a1/cover?h=abc' })}
        api={api}
      />,
    )
    const img = container.querySelector('img')
    expect(img?.getAttribute('src')).toBe('/api/artifacts/a1/cover?h=abc')
    expect(img?.getAttribute('alt')).toBe('Quarterly review')
    expect(img?.getAttribute('loading')).toBe('lazy')
    expect(img?.getAttribute('decoding')).toBe('async')
    expect(img?.getAttribute('width')).toBe('1200')
    expect(img?.getAttribute('height')).toBe('630')
    expect(img?.getAttribute('srcset')).toBe(
      '/api/artifacts/a1/cover?h=abc&w=480 480w, /api/artifacts/a1/cover?h=abc 1200w',
    )
    expect(img?.getAttribute('sizes')).toBe('(max-width: 640px) 100vw, 33vw')
    expect(container.querySelector('iframe')).toBeNull()
  })

  it('uses the cover for an extracted source too', () => {
    expect(coverImageUrl(row({ cover_source: 'extracted', cover_url: '/c' }))).toBe('/c')
  })

  it('keeps the live preview for a generated cover or no cover fields', () => {
    expect(coverImageUrl(row({ cover_source: 'generated', cover_url: '/c' }))).toBeNull()
    expect(coverImageUrl(row({}))).toBeNull()
    const { container } = render(
      <ArtifactPreview row={row({ cover_source: 'generated', cover_url: '/c' })} api={api} />,
    )
    expect(container.querySelector('img')).toBeNull()
    expect(container.querySelector('[data-preview="cover"]')).toBeNull()
  })
})
