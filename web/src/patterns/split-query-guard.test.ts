import { readFileSync, readdirSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import { SPLIT_QUERY } from './useNarrow'

const PATTERNS = __dirname
const normal = (query: string) => query.replace(/\s+/g, ' ').trim()

function splitPreludes(): { file: string; query: string }[] {
  return readdirSync(PATTERNS)
    .filter((name) => name.endsWith('.css'))
    .flatMap((name) => {
      const css = readFileSync(join(PATTERNS, name), 'utf8')
      return [...css.matchAll(/@media([^{]+)\{/g)]
        .map((match) => normal(match[1] ?? ''))
        .filter((query) => query.includes('(max-width: 939px)'))
        .map((query) => ({ file: name, query }))
    })
}

describe('split layout media query', () => {
  it('every stylesheet that switches the split layout uses SPLIT_QUERY', () => {
    const preludes = splitPreludes()
    expect(preludes.length).toBeGreaterThan(0)
    for (const { file, query } of preludes)
      expect({ file, query }).toEqual({ file, query: normal(SPLIT_QUERY) })
  })
})
