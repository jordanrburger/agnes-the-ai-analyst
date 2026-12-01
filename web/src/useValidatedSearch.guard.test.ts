import ts from 'typescript'
import { expect, it } from 'vitest'

const routes = import.meta.glob<string>(['./routes/**/*.{ts,tsx}', '!**/*.test.{ts,tsx}'], {
  eager: true,
  query: '?raw',
  import: 'default',
})

it('requires route components to read search through useValidatedSearch', () => {
  const findings = Object.entries(routes).flatMap(([path, source]) => {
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
  expect(findings, 'Use useValidatedSearch(Route) for route search reads').toEqual([])
})
