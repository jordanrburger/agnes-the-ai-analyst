import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'
import { describe, expect, it } from 'vitest'
import rawBaseline from './list-row-baseline.json'

const baseline: { files: string[] } = rawBaseline

const SRC = join(__dirname, '..')
const ROOTS = [join(SRC, 'features'), join(SRC, 'routes')]

function sourceFiles(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const full = join(dir, name)
    if (statSync(full).isDirectory()) return sourceFiles(full)
    return name.endsWith('.tsx') && !/\.(test|stories)\.tsx$/.test(name) ? [full] : []
  })
}

const ROW_BUTTON = /<Button\b(?:[^>]|=>)*?\bclassName=(?:"[^"]*|'[^']*|\{[^}]*)(?:^|[^a-z])row/

export function buttonRows(source: string): boolean {
  return ROW_BUTTON.test(source)
}

const offenders = ROOTS.flatMap(sourceFiles)
  .filter((file) => buttonRows(readFileSync(file, 'utf8')))
  .map((file) => relative(SRC, file).split('\\').join('/'))

const RULES =
  'A clickable row is ListRow, never a Button with row content. See the Rules story at Patterns/ListRow.'

describe('a-clickable-row-is-a-row: list row guard', () => {
  it('spots a Button whose className names a row, and nothing else', () => {
    expect(buttonRows(`<Button variant="invisible" className="run-index__row" />`)).toBe(true)
    expect(buttonRows(`<Button\n  className="agent-row run"\n/>`)).toBe(true)
    expect(buttonRows(`<Button className="toolbar-action" />`)).toBe(false)
    expect(buttonRows(`<ListRow className="row" />`)).toBe(false)
  })

  it('lets no feature or route add a Button row', () => {
    const added = offenders.filter((f) => !baseline.files.includes(f))
    expect(added, RULES).toEqual([])
  })

  it('only shrinks the baseline: a file that migrated leaves it', () => {
    const stale = baseline.files.filter((f) => !offenders.includes(f))
    expect(stale, 'Remove these from list-row-baseline.json; it may only shrink.').toEqual([])
  })
})
