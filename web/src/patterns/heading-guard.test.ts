import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'
import ts from 'typescript'
import { describe, expect, it } from 'vitest'
import baseline from './heading-baseline.json'

const SRC = join(__dirname, '..')
const ROOTS = [join(SRC, 'routes'), join(SRC, 'features')]

function sourceFiles(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const full = join(dir, name)
    if (statSync(full).isDirectory()) return sourceFiles(full)
    return name.endsWith('.tsx') && !/\.(test|stories)\.tsx$/.test(name) ? [full] : []
  })
}

export function rawTitleTags(source: string): number {
  const sf = ts.createSourceFile('x.tsx', source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX)
  let found = 0
  const visit = (node: ts.Node): void => {
    if (
      (ts.isJsxOpeningElement(node) || ts.isJsxSelfClosingElement(node)) &&
      /^h[12]$/.test(node.tagName.getText(sf))
    )
      found += 1
    if (ts.isStringLiteral(node) && /^h[12]$/.test(node.text)) found += 1
    ts.forEachChild(node, visit)
  }
  visit(sf)
  return found
}

const found = ROOTS.flatMap(sourceFiles)
  .map((file) => ({
    file: relative(SRC, file).split('\\').join('/'),
    count: rawTitleTags(readFileSync(file, 'utf8')),
  }))
  .filter((u) => u.count > 0)

const RULES =
  'A page or record title is PageHeader, ListPaneHeader, ActorHeader or RecordTitle; a section under it is SectionTitle or IndexSection, and a SectionCard right under a record title takes titleAs={usePaneSectionTag()}. They pick h1, h2 or h3 from where they sit and take their look from a class. See "Headings" in web/src/patterns/README.md.'

describe('heading guard', () => {
  it('counts raw h1 and h2 elements, and nothing else', () => {
    expect(rawTitleTags('const a = <><h1>A</h1><h2 className="x">B</h2><h3>C</h3></>')).toBe(2)
    expect(rawTitleTags('const a = <RecordTitle>A</RecordTitle>')).toBe(0)
    expect(rawTitleTags("const T = page ? 'h1' : 'h2'; const a = <Card.Title as=\"h2\" />")).toBe(3)
  })

  it('lets no new route or feature write its own h1 or h2', () => {
    const allowed = baseline as Record<string, number>
    const added = found
      .filter((u) => u.count > (allowed[u.file] ?? 0))
      .map((u) => `${u.file}: ${u.count}`)
    expect(added, `Use the shared title patterns instead of a raw h1 or h2. ${RULES}`).toEqual([])
  })

  it('only shrinks the baseline: a file that migrated leaves it or lowers its count', () => {
    const now = new Map(found.map((u) => [u.file, u.count]))
    const stale = Object.entries(baseline as Record<string, number>)
      .filter(([file, count]) => (now.get(file) ?? 0) < count)
      .map(([file, count]) => `${file}: ${count} → ${now.get(file) ?? 0}`)
    expect(stale, `Lower these in heading-baseline.json; it may only shrink. ${RULES}`).toEqual([])
  })
})
