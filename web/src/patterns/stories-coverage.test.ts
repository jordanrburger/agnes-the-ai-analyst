import { existsSync, readFileSync, readdirSync } from 'node:fs'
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

export function exportedComponents(source: string): string[] {
  return [...source.matchAll(/^export (?:function|const) ([A-Z][A-Za-z0-9]*)/gm)].map(
    ([, name]) => name as string,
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

  it('finds exported components and skips types and hooks', () => {
    expect(
      exportedComponents(
        'export function FacetFilter() {}\nexport const FacetChips = () => null\nexport function useFacetMenu() {}\nexport type Facet = {}\nfunction Local() {}',
      ),
    ).toEqual(['FacetFilter', 'FacetChips'])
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
  it('every exported component appears in its module story', () => {
    const uncovered = patternModules(readdirSync(PATTERNS)).flatMap((name) => {
      const story = join(PATTERNS, name.replace(/\.tsx$/, '.stories.tsx'))
      if (!existsSync(story)) return []
      const storySource = readFileSync(story, 'utf8')
      return exportedComponents(readFileSync(join(PATTERNS, name), 'utf8'))
        .filter((component) => !new RegExp(`\\b${component}\\b`).test(storySource))
        .map((component) => `${component} (${name})`)
    })
    expect(
      uncovered,
      `Every component a pattern module exports is shown in that module's story (.claude/rules/frontend-patterns.md). Missing: ${uncovered.join(', ')}`,
    ).toEqual([])
  })
})
