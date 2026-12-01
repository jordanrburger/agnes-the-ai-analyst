import { globSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import ts from 'typescript'
import { expect, it } from 'vitest'

it('requires route and feature components to read search through useValidatedSearch', () => {
  const root = import.meta.dirname
  const paths = globSync('{routes,features}/**/*.{ts,tsx}', { cwd: root })
  const findings = paths.flatMap((path) => {
    if (/\.(test|stories)\.tsx?$/.test(path)) return []
    const source = readFileSync(join(root, path), 'utf8')
    if (!source.includes('useSearch')) return []
    const file = ts.createSourceFile(path, source, ts.ScriptTarget.Latest, true)
    const lines: string[] = []
    function visit(node: ts.Node) {
      if (
        (ts.isPropertyAccessExpression(node) && node.name.text === 'useSearch') ||
        (ts.isElementAccessExpression(node) &&
          ts.isStringLiteral(node.argumentExpression) &&
          node.argumentExpression.text === 'useSearch') ||
        (ts.isImportSpecifier(node) && (node.propertyName ?? node.name).text === 'useSearch') ||
        (ts.isBindingElement(node) &&
          (node.propertyName ?? node.name).getText(file) === 'useSearch')
      ) {
        const { line } = file.getLineAndCharacterOfPosition(node.getStart(file))
        lines.push(`${path}:${line + 1}`)
      }
      ts.forEachChild(node, visit)
    }
    visit(file)
    return lines
  })
  expect(
    findings,
    'Read search with useValidatedSearch(Route) and pass it to feature code',
  ).toEqual([])
})
