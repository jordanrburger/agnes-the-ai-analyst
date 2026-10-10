import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'

const modules = import.meta.glob(['./[A-Z]*.tsx', '!./*.test.tsx', '!./*.stories.tsx'], {
  eager: true,
})

export function catalogueEntries(markdown: string): Set<string> {
  const lines = markdown.split('\n').filter((line) => /^\s*(\||- )/.test(line))
  return new Set(
    lines.flatMap((line) =>
      [...line.matchAll(/`([A-Z][A-Za-z0-9]*)`/g)].map(([, name]) => name as string),
    ),
  )
}

export function exportedComponentNames(exports: Record<string, unknown>): string[] {
  return Object.entries(exports)
    .filter(([name, value]) => /^[A-Z][a-z]/.test(name) && typeof value === 'function')
    .map(([name]) => name)
}

describe('pattern catalogue', () => {
  it('reads entries only from table rows and list items', () => {
    expect([
      ...catalogueEntries(
        '| Need | `FactList` |\n- `PageHeader`: rendered\nProse naming `CodeBlock`.',
      ),
    ]).toEqual(['FactList', 'PageHeader'])
  })

  it('picks exported components and skips hooks and constants', () => {
    expect(
      exportedComponentNames({ FacetFilter: () => null, useFacetMenu: () => null, ARCHETYPES: [] }),
    ).toEqual(['FacetFilter'])
  })

  it('gives every exported pattern component a catalogue entry', () => {
    const entries = catalogueEntries(readFileSync(join(__dirname, 'README.md'), 'utf8'))
    const missing = Object.entries(modules).flatMap(([path, exports]) =>
      exportedComponentNames(exports as Record<string, unknown>)
        .filter((name) => !entries.has(name))
        .map((name) => `${name} (${path.slice(2)})`),
    )
    expect(
      missing,
      `web/src/patterns/README.md is the map agents read before planning a page; add a table row or list item for: ${missing.join(', ')}`,
    ).toEqual([])
  })
})
