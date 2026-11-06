import ts from 'typescript'

export const SCANNED = ['routes', 'features']

export const FILES = /\.tsx$/
export const PRINCIPLE = 'external-links-say-so'

export interface Finding {
  what: string
  line: number
}

export function handMadeNewTabs(source: string): Finding[] {
  const sf = ts.createSourceFile('x.tsx', source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX)
  const found: Finding[] = []
  const designLink = new Set<string>()
  for (const statement of sf.statements)
    if (
      ts.isImportDeclaration(statement) &&
      ts.isStringLiteral(statement.moduleSpecifier) &&
      statement.moduleSpecifier.text === '@keboola/design'
    ) {
      const bindings = statement.importClause?.namedBindings
      if (bindings && ts.isNamedImports(bindings))
        for (const el of bindings.elements)
          if ((el.propertyName ?? el.name).text === 'Link') designLink.add(el.name.text)
    }
  const visit = (node: ts.Node): void => {
    const head = ts.isJsxSelfClosingElement(node)
      ? node
      : ts.isJsxElement(node)
        ? node.openingElement
        : undefined
    if (head) {
      const tag = head.tagName.getText(sf)
      const line = sf.getLineAndCharacterOfPosition(node.getStart(sf)).line + 1
      if (designLink.has(tag)) found.push({ what: `<${tag}> from @keboola/design`, line })
      const target = head.attributes.properties.find(
        (a) => ts.isJsxAttribute(a) && a.name.getText(sf) === 'target',
      )
      if (
        target &&
        ts.isJsxAttribute(target) &&
        target.initializer &&
        ts.isStringLiteral(target.initializer) &&
        target.initializer.text === '_blank'
      )
        found.push({ what: `<${tag} target="_blank">`, line })
    }
    if (
      ts.isPropertyAssignment(node) &&
      node.name.getText(sf) === 'target' &&
      ts.isStringLiteral(node.initializer) &&
      node.initializer.text === '_blank'
    )
      found.push({
        what: "an object with target: '_blank'",
        line: sf.getLineAndCharacterOfPosition(node.getStart(sf)).line + 1,
      })
    ts.forEachChild(node, visit)
  }
  visit(sf)
  return found
}

export function findings(source: string, file: string): { line: number; what: string }[] {
  void file
  return (
    source.includes('_blank') || source.includes('@keboola/design') ? handMadeNewTabs(source) : []
  ).map((o) => ({ line: o.line, what: o.what }))
}
