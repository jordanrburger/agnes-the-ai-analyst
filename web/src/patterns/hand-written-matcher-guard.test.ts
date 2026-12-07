import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'
import { describe, expect, it } from 'vitest'
import rawBaseline from './hand-written-matcher-baseline.json'

const baseline: { files: string[] } = rawBaseline

const SRC = join(__dirname, '..')

const SCANNED = ['features', 'routes']

const HAND_WRITTEN = /\.to(?:Locale)?LowerCase\(\)\.includes\(/

export const handWritten = (source: string): boolean => HAND_WRITTEN.test(source)

function sourceFiles(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const full = join(dir, name)
    if (statSync(full).isDirectory()) return sourceFiles(full)
    return /\.tsx?$/.test(name) && !/\.(test|stories)\.tsx?$/.test(name) ? [full] : []
  })
}

const offenders = SCANNED.flatMap((dir) => sourceFiles(join(SRC, dir)))
  .filter((file) => handWritten(readFileSync(file, 'utf8')))
  .map((file) => relative(SRC, file).split('\\').join('/'))

const RULE =
  'A search matches with matchesAllTerms from patterns/quickFilter, so it ignores case and diacritics and needs every term — see docs/ux-principles/list-quick-filter.md.'

describe('one matcher: hand-written search guard', () => {
  it('spots a lower-cased includes and nothing else', () => {
    expect(handWritten(`name.toLowerCase().includes(q)`)).toBe(true)
    expect(handWritten(`name.toLocaleLowerCase().includes(q)`)).toBe(true)
    expect(handWritten(`matchesAllTerms(name, q)`)).toBe(false)
    expect(handWritten(`names.includes(q)`)).toBe(false)
  })

  it('no new file matches by hand', () => {
    const added = offenders.filter((file) => !baseline.files.includes(file))
    expect(added, RULE).toEqual([])
  })

  it('the baseline only shrinks', () => {
    const cleared = baseline.files.filter((file) => !offenders.includes(file))
    expect(
      cleared,
      'These files no longer match by hand: remove them from hand-written-matcher-baseline.json.',
    ).toEqual([])
  })
})
