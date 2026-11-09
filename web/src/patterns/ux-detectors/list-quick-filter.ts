import ts from 'typescript'

export const SCANNED = ['routes', 'features']

export const FILES = /\.tsx$/
export const PRINCIPLE = 'list-quick-filter'

export interface Offender {
  tag: string
  line: number
}

export function patternBindings(sf: ts.SourceFile): Map<string, string> {
  const bindings = new Map<string, string>()
  const declared = new Set<string>()
  const visit = (node: ts.Node): void => {
    if (
      ts.isImportDeclaration(node) &&
      ts.isStringLiteral(node.moduleSpecifier) &&
      /(^|\/)patterns(\/index|\/IndexPage|\/IndexSection)?$/.test(node.moduleSpecifier.text) &&
      node.importClause?.namedBindings &&
      ts.isNamedImports(node.importClause.namedBindings)
    )
      for (const el of node.importClause.namedBindings.elements) {
        const imported = (el.propertyName ?? el.name).text
        if (imported === 'IndexPage' || imported === 'IndexSection')
          bindings.set(el.name.text, imported)
      }
    if (
      (ts.isFunctionDeclaration(node) ||
        ts.isClassDeclaration(node) ||
        ts.isVariableDeclaration(node)) &&
      node.name &&
      ts.isIdentifier(node.name)
    )
      declared.add(node.name.text)
    ts.forEachChild(node, visit)
  }
  visit(sf)
  for (const name of declared) bindings.delete(name)
  return bindings
}

export function listsWithoutSearch(source: string): Offender[] {
  const sf = ts.createSourceFile(
    'file.tsx',
    source,
    ts.ScriptTarget.Latest,
    true,
    ts.ScriptKind.TSX,
  )
  const bindings = patternBindings(sf)
  const offenders: Offender[] = []
  const sharedSearch = (attr: ts.JsxAttributeLike | undefined): boolean => {
    const init = attr && ts.isJsxAttribute(attr) ? attr.initializer : undefined
    const expr = init && ts.isJsxExpression(init) ? init.expression : undefined
    return (
      !!expr &&
      ts.isObjectLiteralExpression(expr) &&
      expr.properties.some((p) => p.name?.getText(sf) === 'search')
    )
  }
  const visit = (node: ts.Node, covered: boolean): void => {
    const head = ts.isJsxElement(node)
      ? node.openingElement
      : ts.isJsxSelfClosingElement(node)
        ? node
        : undefined
    const kind = head && bindings.get(head.tagName.getText(sf))
    if (!head || !kind) {
      ts.forEachChild(node, (child) => visit(child, covered))
      return
    }
    const attrs = new Map(
      head.attributes.properties.flatMap((a) =>
        ts.isJsxAttribute(a) ? [[a.name.getText(sf), a] as const] : [],
      ),
    )
    const container = kind === 'IndexPage' && attrs.has('sections')
    const filteredByShared = covered && attrs.has('sectionId')
    if (!container && !filteredByShared && !attrs.has('search'))
      offenders.push({
        tag: kind,
        line: sf.getLineAndCharacterOfPosition(head.getStart(sf)).line + 1,
      })
    const sharedSections =
      container && sharedSearch(attrs.get('sharedToolbar')) ? attrs.get('sections') : undefined
    for (const attr of head.attributes.properties) visit(attr, attr === sharedSections)
    if (ts.isJsxElement(node)) for (const child of node.children) visit(child, false)
  }
  visit(sf, false)
  return offenders
}

export const MAY_RENDER_LIST = /\bIndex(?:Page|Section)\b/

export function findings(source: string, file: string): { line: number; what: string }[] {
  void file
  return MAY_RENDER_LIST.test(source)
    ? listsWithoutSearch(source).map((o) => ({
        line: o.line,
        what: `<${o.tag}> list with no quick filter`,
      }))
    : []
}
