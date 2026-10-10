import { readFileSync, readdirSync } from 'node:fs'
import { createRequire } from 'node:module'
import { join, relative } from 'node:path'
import { describe, expect, it } from 'vitest'

const WEB = join(__dirname, '..')
const compiled = readFileSync(
  createRequire(join(WEB, 'package.json')).resolve('@keboola/design/styles/compiled'),
  'utf8',
)

const selectors = new Set(
  Array.from(compiled.matchAll(/\.(tw\\:(?:\\.|[\w-])+)/g), (m) => m[1] ?? ''),
)

function sources(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const path = join(dir, entry.name)
    if (entry.isDirectory()) return sources(path)
    return /\.tsx?$/.test(entry.name) && !/\.test\.tsx?$/.test(entry.name) ? [path] : []
  })
}

describe('tw: utilities', () => {
  it('every tw: class in src/ exists in the precompiled design-system stylesheet (use an inline style for arbitrary values)', () => {
    const missing: string[] = []
    for (const file of sources(join(WEB, 'src'))) {
      const text = readFileSync(file, 'utf8')
      for (const match of text.matchAll(/tw:[\w:./[\](),%#!-]+/g)) {
        const escaped = match[0].replace(/[:./[\](),%#!]/g, (ch) => `\\${ch}`)
        if (!selectors.has(escaped)) missing.push(`${relative(WEB, file)}: ${match[0]}`)
      }
    }
    expect(missing).toEqual([])
  })
})
