import { describe, expect, it } from 'vitest'
import { parseEmbedRequest, playerSrc, publicLink } from './embedRequest'

const base = { type: 'agnes:embed-play', v: 1, title: 'T' }

describe('parseEmbedRequest', () => {
  it('accepts each external provider with its bounded fields', () => {
    expect(
      parseEmbedRequest({ ...base, provider: 'youtube', fields: { id: 'dQw4w9WgXcQ' } }),
    ).not.toBeNull()
    expect(
      parseEmbedRequest({
        ...base,
        provider: 'vimeo',
        fields: { id: '76979871', h: '8272103f6e' },
      }),
    ).not.toBeNull()
    expect(
      parseEmbedRequest({
        ...base,
        provider: 'figma',
        fields: { id: 'AbCdEfGhIjKlMnOpQr', k: 'design', n: '1-2' },
      }),
    ).not.toBeNull()
  })

  it.each([
    ['google sheets', { provider: 'google_sheets', fields: { id: '1'.repeat(44) } }],
    ['unknown provider', { provider: 'dailymotion', fields: { id: 'x' } }],
    ['prototype key', { provider: 'constructor', fields: { id: 'x' } }],
    ['missing required field', { provider: 'figma', fields: { id: 'AbCdEfGhIjKlMnOpQr' } }],
    ['array fields', { provider: 'youtube', fields: ['dQw4w9WgXcQ'] }],
    ['non-string field', { provider: 'vimeo', fields: { id: 76979871 } }],
    ['bad figma kind', { provider: 'figma', fields: { id: 'AbCdEfGhIjKlMnOpQr', k: 'file' } }],
    ['trailing newline in a field', { provider: 'youtube', fields: { id: 'dQw4w9WgXcQ\n' } }],
    ['url smuggled in a field', { provider: 'youtube', fields: { id: 'https://evil.example' } }],
  ])('rejects %s', (_name, extra) => {
    expect(parseEmbedRequest({ ...base, ...extra })).toBeNull()
  })

  it('rejects an empty or oversized title', () => {
    const ok = { ...base, provider: 'youtube', fields: { id: 'dQw4w9WgXcQ' } }
    expect(parseEmbedRequest({ ...ok, title: '' })).toBeNull()
    expect(parseEmbedRequest({ ...ok, title: 'x'.repeat(201) })).toBeNull()
    expect(parseEmbedRequest({ ...ok, title: 'x'.repeat(200) })).not.toBeNull()
  })
})

describe('player address', () => {
  it('is built from the reader origin and typed fields only', () => {
    const request = parseEmbedRequest({
      ...base,
      provider: 'vimeo',
      fields: { id: '76979871', h: '8272103f6e' },
    })
    expect(request && playerSrc('https://hub.example.com', request)).toBe(
      'https://hub.example.com/_embed/play?p=vimeo&id=76979871&h=8272103f6e',
    )
    expect(request && publicLink(request)).toBe('https://vimeo.com/76979871/8272103f6e')
  })
})
