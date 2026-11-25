import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import { canEmbed, parseEmbedUrl } from './embedUrl'

interface Vector {
  name: string
  input: string
  expect: { provider: string; fields: Record<string, string> } | null
}

const VECTORS = JSON.parse(
  readFileSync(
    join(__dirname, '..', '..', '..', '..', 'tests', 'fixtures', 'artifact_embed_vectors.json'),
    'utf8',
  ),
) as Vector[]

describe('embed URL parser', () => {
  it.each(VECTORS)('agrees with the server on $name', ({ input, expect: wanted }) => {
    const ref = parseEmbedUrl(input)
    expect(ref && { provider: ref.provider, fields: ref.fields }).toEqual(
      wanted && { provider: wanted.provider, fields: wanted.fields },
    )
    expect(canEmbed(input)).toBe(wanted !== null)
  })

  it('refuses anything that is not a string', () => {
    expect(canEmbed(null)).toBe(false)
    expect(canEmbed(42)).toBe(false)
  })
})
