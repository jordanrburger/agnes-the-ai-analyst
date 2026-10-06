import { existsSync, readdirSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'

const PATTERNS = __dirname

export function patternModules(names: string[]): string[] {
  return names.filter(
    (name) =>
      /^[A-Z][A-Za-z0-9]*\.tsx$/.test(name) &&
      !name.endsWith('.test.tsx') &&
      !name.endsWith('.stories.tsx'),
  )
}

describe('pattern stories', () => {
  it('picks PascalCase modules and skips tests, stories and helpers', () => {
    expect(
      patternModules([
        'PageHeader.tsx',
        'PageHeader.test.tsx',
        'PageHeader.stories.tsx',
        'facets.ts',
        'index.ts',
        'patterns.css',
      ]),
    ).toEqual(['PageHeader.tsx'])
  })

  it('every pattern module has a sibling story', () => {
    const missing = patternModules(readdirSync(PATTERNS))
      .map((name) => name.replace(/\.tsx$/, '.stories.tsx'))
      .filter((story) => !existsSync(join(PATTERNS, story)))
    expect(
      missing,
      `Every module in web/src/patterns/ ships with a story (.claude/rules/frontend-patterns.md). Add: ${missing.join(', ')}`,
    ).toEqual([])
  })
})
