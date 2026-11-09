import ts from 'typescript'

export const SCANNED = ['routes', 'features']

export const FILES = /\.tsx$/
export const PRINCIPLE = 'list-state-in-url'

export interface Finding {
  what: string
  line: number
}

export const SEARCH_CONTROL = /^(ListSearch|SearchInput)$/

export const SEARCH_SETTER = /^set\w*(Term|Search|Query)$/

export function searchInComponentState(source: string): Finding[] {
  const sf = ts.createSourceFile('x.tsx', source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX)
  const declared = new Map<ts.Node, Set<string>>()
  const scope = (node: ts.Node): ts.Node => {
    for (let up: ts.Node | undefined = node.parent; up; up = up.parent)
      if (ts.isFunctionLike(up)) return up
    return sf
  }
  const collect = (node: ts.Node): void => {
    if (
      ts.isVariableDeclaration(node) &&
      ts.isArrayBindingPattern(node.name) &&
      node.initializer &&
      ts.isCallExpression(node.initializer) &&
      node.initializer.expression.getText(sf) === 'useState'
    ) {
      const setter = node.name.elements[1]
      if (setter && ts.isBindingElement(setter)) {
        const owner = scope(node)
        declared.set(owner, (declared.get(owner) ?? new Set()).add(setter.name.getText(sf)))
      }
    }
    ts.forEachChild(node, collect)
  }
  collect(sf)
  const ownerOf = (name: string, at: ts.Node): ts.Node | undefined => {
    for (let up: ts.Node | undefined = at; up; up = up.parent)
      if ((ts.isFunctionLike(up) || up === sf) && declared.get(up)?.has(name)) return up
    return undefined
  }
  const fed = (node: ts.Node | undefined): string | undefined => {
    if (!node) return undefined
    if (ts.isIdentifier(node) && ownerOf(node.text, node)) return node.text
    return ts.forEachChild(node, fed)
  }
  const reported = new Map<string, number>()
  const report = (setter: string | undefined, node: ts.Node) => {
    if (!setter) return
    const owner = ownerOf(setter, node)
    if (!owner) return
    const key = `${setter}@${owner.getStart(sf)}`
    if (reported.has(key)) return
    reported.set(key, sf.getLineAndCharacterOfPosition(node.getStart(sf)).line + 1)
  }
  const visit = (node: ts.Node): void => {
    const search =
      ts.isPropertyAssignment(node) && node.name.getText(sf) === 'search'
        ? node.initializer
        : ts.isJsxAttribute(node) &&
            node.name.getText(sf) === 'search' &&
            node.initializer &&
            ts.isJsxExpression(node.initializer)
          ? node.initializer.expression
          : undefined
    if (search && ts.isObjectLiteralExpression(search)) {
      const onChange = search.properties.find((p) => p.name?.getText(sf) === 'onChange')
      report(fed(onChange), node)
    }
    const head = ts.isJsxSelfClosingElement(node)
      ? node
      : ts.isJsxElement(node)
        ? node.openingElement
        : undefined
    if (head && SEARCH_CONTROL.test(head.tagName.getText(sf)))
      for (const attr of head.attributes.properties)
        if (
          ts.isJsxAttribute(attr) &&
          ['onChange', 'onValueChange'].includes(attr.name.getText(sf))
        )
          report(fed(attr), node)
    const handed =
      ts.isShorthandPropertyAssignment(node) ||
      (ts.isPropertyAssignment(node) && ts.isIdentifier(node.initializer)) ||
      (ts.isJsxAttribute(node) &&
        node.initializer &&
        ts.isJsxExpression(node.initializer) &&
        node.initializer.expression &&
        ts.isIdentifier(node.initializer.expression))
    if (handed) {
      const name = ts.isShorthandPropertyAssignment(node)
        ? node.name.text
        : ts.isPropertyAssignment(node)
          ? node.initializer.getText(sf)
          : (node as ts.JsxAttribute).initializer!.getText(sf).replace(/[{}]/g, '')
      if (SEARCH_SETTER.test(name)) report(name, node)
    }
    ts.forEachChild(node, visit)
  }
  visit(sf)
  return [...reported.values()].map((line) => ({
    what: 'a list search kept in component state',
    line,
  }))
}

export function findings(source: string, file: string): { line: number; what: string }[] {
  void file
  return (source.includes('useState') ? searchInComponentState(source) : []).map((o) => ({
    line: o.line,
    what: o.what,
  }))
}
