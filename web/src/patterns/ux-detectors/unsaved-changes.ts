import ts from 'typescript'

export const SCANNED = ['routes', 'features']

export const FILES = /\.tsx$/
export const PRINCIPLE = 'unsaved-changes'

export const GUARDED_HOSTS = new Set([
  'DialogShell',
  'ConfirmAction',
  'SidePanel',
  'PanelSteps',
  'FormPage',
  'BuilderShell',
])

export function tagOf(node: ts.Node): string | null {
  if (ts.isJsxElement(node)) return node.openingElement.tagName.getText()
  if (ts.isJsxSelfClosingElement(node)) return node.tagName.getText()
  return null
}

export function hasOnSubmit(attrs: ts.JsxAttributes): boolean {
  return attrs.properties.some(
    (attr) => ts.isJsxAttribute(attr) && attr.name.getText() === 'onSubmit',
  )
}

export function unguardedForms(source: string): number[] {
  const sf = ts.createSourceFile(
    'file.tsx',
    source,
    ts.ScriptTarget.Latest,
    true,
    ts.ScriptKind.TSX,
  )
  let guarded: boolean
  let forms: number[] = []
  const visit = (node: ts.Node, hosted: boolean): void => {
    if (
      ts.isCallExpression(node) &&
      ts.isIdentifier(node.expression) &&
      (node.expression.text === 'useBlocker' || node.expression.text === 'useFormSections')
    )
      guarded = true
    const tag = tagOf(node)
    if (tag === 'LeaveGuard') guarded = true
    const head = ts.isJsxElement(node)
      ? node.openingElement
      : ts.isJsxSelfClosingElement(node)
        ? node
        : null
    if (tag === 'form' && head && hasOnSubmit(head.attributes) && !hosted)
      forms.push(sf.getLineAndCharacterOfPosition(node.getStart(sf)).line + 1)
    const inside = hosted || (tag !== null && GUARDED_HOSTS.has(tag))
    ts.forEachChild(node, (child) => visit(child, inside))
  }
  const marked = sf.statements.some((statement) => {
    if (!ts.isExpressionStatement(statement) || !ts.isCallExpression(statement.expression))
      return false
    const [host] = statement.expression.arguments
    return (
      ts.isIdentifier(statement.expression.expression) &&
      statement.expression.expression.text === 'hostedIn' &&
      host !== undefined &&
      ts.isStringLiteral(host) &&
      GUARDED_HOSTS.has(host.text)
    )
  })
  if (marked) return []
  const unguarded: number[] = []
  for (const statement of sf.statements) {
    guarded = false
    forms = []
    visit(statement, false)
    if (!guarded) unguarded.push(...forms)
  }
  return unguarded
}

export function findings(source: string, file: string): { line: number; what: string }[] {
  void file
  return unguardedForms(source).map((line) => ({
    line,
    what: 'a form with no unsaved-changes guard',
  }))
}
