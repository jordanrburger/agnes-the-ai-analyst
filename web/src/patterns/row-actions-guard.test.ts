import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'
import ts from 'typescript'
import { describe, expect, it } from 'vitest'
import baseline from './row-actions-baseline.json'

const SRC = join(__dirname, '..')
const ROOTS = [join(SRC, 'routes'), join(SRC, 'features')]

function sourceFiles(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const full = join(dir, name)
    if (statSync(full).isDirectory()) return sourceFiles(full)
    return /\.tsx?$/.test(name) && !/\.(test|stories)\.tsx?$/.test(name) ? [full] : []
  })
}

export function usesFunctionFormRowActions(source: string): boolean {
  const sf = ts.createSourceFile('x.tsx', source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX)
  let found = false
  const visit = (node: ts.Node): void => {
    if (ts.isPropertyAssignment(node) && node.name.getText(sf) === 'rowActions') {
      if (!ts.isObjectLiteralExpression(node.initializer)) found = true
    }
    if (ts.isShorthandPropertyAssignment(node) && node.name.getText(sf) === 'rowActions')
      found = true
    if (ts.isJsxAttribute(node) && node.name.getText(sf) === 'rowActions') {
      const init = node.initializer
      const value = init && ts.isJsxExpression(init) ? init.expression : undefined
      if (!value || !ts.isObjectLiteralExpression(value)) found = true
    }
    ts.forEachChild(node, visit)
  }
  visit(sf)
  return found
}

const users = ROOTS.flatMap(sourceFiles)
  .filter((file) => usesFunctionFormRowActions(readFileSync(file, 'utf8')))
  .map((file) => relative(SRC, file).split('\\').join('/'))

const RULES =
  'New lists pass rowActions as { quick?, menu } (quiet trailing actions). See the QuietRowActions story at Patterns/IndexBody.'

describe('row actions guard', () => {
  it('tells the function form from the structured form', () => {
    expect(usesFunctionFormRowActions('const a = { rowActions: (r) => <b /> }')).toBe(true)
    expect(usesFunctionFormRowActions('const a = <IndexBody rowActions={fn} />')).toBe(true)
    expect(usesFunctionFormRowActions('const a = { rowActions }')).toBe(true)
    expect(usesFunctionFormRowActions('const a = { rowActions: { menu: () => [] } }')).toBe(false)
    expect(usesFunctionFormRowActions('const a = <IndexBody rowActions={{ menu }} />')).toBe(false)
  })

  it('lets no new route or feature pass function-form rowActions', () => {
    expect(
      users.filter((f) => !baseline.functionForm.includes(f)),
      RULES,
    ).toEqual([])
  })

  it('only shrinks the baseline: a file that migrated leaves it', () => {
    expect(
      baseline.functionForm.filter((f) => !users.includes(f)),
      'Remove these from row-actions-baseline.json; it may only shrink.',
    ).toEqual([])
  })
})
