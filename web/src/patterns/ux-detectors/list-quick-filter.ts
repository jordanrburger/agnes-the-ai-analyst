import ts from 'typescript'

export const SCANNED = ['routes', 'features']

export const FILES = /\.tsx$/
export const PRINCIPLE = 'list-quick-filter'

export interface Offender {
  tag: string
  line: number
  problem?: 'debt' | 'paginated'
}

const SEARCH_DECLARED = new Set(['ActivityList', 'CollapsibleList', 'LandingList'])

const PAGINATED = /\bLoadMore\b|\bfetchNextPage\b|\bhasNextPage\b|\buseInfiniteQuery\b/

export function patternBindings(sf: ts.SourceFile): Map<string, string> {
  const bindings = new Map<string, string>()
  const declared = new Set<string>()
  const visit = (node: ts.Node): void => {
    if (
      ts.isImportDeclaration(node) &&
      ts.isStringLiteral(node.moduleSpecifier) &&
      /(^|\/)patterns(\/index|\/IndexPage|\/IndexSection|\/ActivityList|\/CollapsibleList|\/LandingPage)?$/.test(
        node.moduleSpecifier.text,
      ) &&
      node.importClause?.namedBindings &&
      ts.isNamedImports(node.importClause.namedBindings)
    )
      for (const el of node.importClause.namedBindings.elements) {
        const imported = (el.propertyName ?? el.name).text
        if (
          imported === 'IndexPage' ||
          imported === 'IndexSection' ||
          SEARCH_DECLARED.has(imported)
        )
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
  const paginated = PAGINATED.test(source)
  const declaredKeys = (attr: ts.JsxAttributeLike | undefined): string[] => {
    const init = attr && ts.isJsxAttribute(attr) ? attr.initializer : undefined
    const expr = init && ts.isJsxExpression(init) ? init.expression : undefined
    return expr && ts.isObjectLiteralExpression(expr)
      ? expr.properties.flatMap((p) => (p.name ? [p.name.getText(sf)] : []))
      : []
  }
  const declarationProblem = (
    attr: ts.JsxAttributeLike | undefined,
  ): Offender['problem'] | undefined => {
    const keys = declaredKeys(attr)
    if (keys.includes('debt')) return 'debt'
    if (paginated && keys.includes('text')) return 'paginated'
    return undefined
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
    const line = sf.getLineAndCharacterOfPosition(head.getStart(sf)).line + 1
    if (SEARCH_DECLARED.has(kind)) {
      const problem = attrs.has('search') ? declarationProblem(attrs.get('search')) : undefined
      if (!attrs.has('search')) offenders.push({ tag: kind, line })
      else if (problem) offenders.push({ tag: kind, line, problem })
      for (const attr of head.attributes.properties) visit(attr, false)
      if (ts.isJsxElement(node)) for (const child of node.children) visit(child, false)
      return
    }
    const container = kind === 'IndexPage' && attrs.has('sections')
    const filteredByShared = covered && attrs.has('sectionId')
    if (!container && !filteredByShared && !attrs.has('search')) offenders.push({ tag: kind, line })
    const sharedSections =
      container && sharedSearch(attrs.get('sharedToolbar')) ? attrs.get('sections') : undefined
    for (const attr of head.attributes.properties) visit(attr, attr === sharedSections)
    if (ts.isJsxElement(node)) for (const child of node.children) visit(child, false)
  }
  visit(sf, false)
  return offenders
}

export const MAY_RENDER_LIST =
  /\b(?:Index(?:Page|Section)|ActivityList|CollapsibleList|LandingList)\b/

export const describeOffender = (o: Offender): string =>
  o.problem === 'debt'
    ? `<${o.tag}> declares its search as debt`
    : o.problem === 'paginated'
      ? `<${o.tag}> filters only the loaded page of a paginated list`
      : `<${o.tag}> list with no quick filter`

export function findings(source: string, file: string): { line: number; what: string }[] {
  void file
  return MAY_RENDER_LIST.test(source)
    ? listsWithoutSearch(source).map((o) => ({
        line: o.line,
        what: describeOffender(o),
      }))
    : []
}
