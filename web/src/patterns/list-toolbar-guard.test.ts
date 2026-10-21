import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'
import ts from 'typescript'
import { describe, expect, it } from 'vitest'
import baseline from './list-toolbar-baseline.json'

const SRC = join(__dirname, '..')
const ROOTS = [join(SRC, 'routes'), join(SRC, 'features')]

function sourceFiles(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const full = join(dir, name)
    if (statSync(full).isDirectory()) return sourceFiles(full)
    return name.endsWith('.tsx') && !/\.(test|stories)\.tsx$/.test(name) ? [full] : []
  })
}

export function listToolbarUses(source: string): { filterSlot: boolean; exclusiveFilter: boolean } {
  const sf = ts.createSourceFile('x.tsx', source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX)
  const found = { filterSlot: false, exclusiveFilter: false }
  const visit = (node: ts.Node): void => {
    if (ts.isJsxOpeningElement(node) || ts.isJsxSelfClosingElement(node)) {
      const tag = node.tagName.getText(sf)
      if (tag === 'ExclusiveFacetFilter') found.exclusiveFilter = true
      if (
        tag === 'IndexPage' &&
        node.attributes.properties.some(
          (p) => ts.isJsxAttribute(p) && p.name.getText(sf) === 'filter',
        )
      )
        found.filterSlot = true
    }
    ts.forEachChild(node, visit)
  }
  visit(sf)
  return found
}

const usesByFile = ROOTS.flatMap(sourceFiles).map((file) => ({
  file: relative(SRC, file).split('\\').join('/'),
  ...listToolbarUses(readFileSync(file, 'utf8')),
}))

const RULES =
  'See the Rules story at Patterns/ListToolbar (web/src/patterns/ListToolbar.stories.tsx).'

describe('list toolbar guard', () => {
  it('spots IndexPage with a filter slot and ExclusiveFacetFilter, and nothing else', () => {
    expect(listToolbarUses('const a = <IndexPage header={h} filter={<X />} />')).toEqual({
      filterSlot: true,
      exclusiveFilter: false,
    })
    expect(
      listToolbarUses('const a = <><ExclusiveFacetFilter facet={f} /><IndexPage header={h} /></>'),
    ).toEqual({ filterSlot: false, exclusiveFilter: true })
    expect(listToolbarUses('const a = <IndexSection filter={x} />')).toEqual({
      filterSlot: false,
      exclusiveFilter: false,
    })
  })

  it('lets no new route or feature use the IndexPage filter slot', () => {
    const found = usesByFile.filter((u) => u.filterSlot).map((u) => u.file)
    const added = found.filter((f) => !baseline.filterSlot.includes(f))
    expect(
      added,
      `New lists pick records with a view tab or the Filter menu, not the legacy filter slot. ${RULES}`,
    ).toEqual([])
  })

  it('lets no new route or feature render ExclusiveFacetFilter as a list filter', () => {
    const found = usesByFile.filter((u) => u.exclusiveFilter).map((u) => u.file)
    const added = found.filter((f) => !baseline.exclusiveFacetFilter.includes(f))
    expect(
      added,
      `New lists use view tabs (with counts) and the Filter menu, not segmented controls or stat cards. ${RULES}`,
    ).toEqual([])
  })

  it('only shrinks the baseline: a file that migrated leaves it', () => {
    const slot = new Set(usesByFile.filter((u) => u.filterSlot).map((u) => u.file))
    const exclusive = new Set(usesByFile.filter((u) => u.exclusiveFilter).map((u) => u.file))
    const stale = [
      ...baseline.filterSlot.filter((f) => !slot.has(f)).map((f) => `filterSlot: ${f}`),
      ...baseline.exclusiveFacetFilter
        .filter((f) => !exclusive.has(f))
        .map((f) => `exclusiveFacetFilter: ${f}`),
    ]
    expect(
      stale,
      `Remove these from list-toolbar-baseline.json; it may only shrink. ${RULES}`,
    ).toEqual([])
  })
})
