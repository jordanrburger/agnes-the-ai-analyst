import ts from 'typescript'

export const SCANNED = ['routes', 'features']

export const FILES = /\.tsx$/
export const PRINCIPLE = 'settings-overview-outcomes'

export const RECORD_SECTION = /(^|-)(activity|history|usage|query-cost|logs?|deployments|sessions)$/

export interface Finding {
  section: string
  what: string
  line: number
}

type Summary = 'missing' | 'fixed' | 'blank' | 'value'

const unwrap = (expr: ts.Expression): ts.Expression =>
  ts.isParenthesizedExpression(expr) ||
  ts.isAsExpression(expr) ||
  ts.isSatisfiesExpression(expr) ||
  ts.isTypeAssertionExpression(expr)
    ? unwrap(expr.expression)
    : expr

export function mayStartClosed(expr: ts.Expression): boolean {
  const inner = unwrap(expr)
  if (ts.isStringLiteralLike(inner)) return inner.text === 'closed'
  if (ts.isConditionalExpression(inner))
    return mayStartClosed(inner.whenTrue) || mayStartClosed(inner.whenFalse)
  if (ts.isBinaryExpression(inner)) return mayStartClosed(inner.left) || mayStartClosed(inner.right)
  return false
}

const isEmpty = (inner: ts.Expression): boolean =>
  inner.kind === ts.SyntaxKind.NullKeyword ||
  (ts.isIdentifier(inner) && inner.text === 'undefined') ||
  ts.isVoidExpression(inner) ||
  (ts.isStringLiteralLike(inner) && inner.text.trim() === '')

const hasNoValues = (attributes: ts.JsxAttributes): boolean =>
  attributes.properties.every(
    (a) => ts.isJsxAttribute(a) && (!a.initializer || ts.isStringLiteral(a.initializer)),
  )

const isStaticJsx = (node: ts.JsxChild): boolean =>
  ts.isJsxText(node) ||
  (ts.isJsxElement(node) &&
    hasNoValues(node.openingElement.attributes) &&
    node.children.every(isStaticJsx)) ||
  (ts.isJsxFragment(node) && node.children.every(isStaticJsx)) ||
  (ts.isJsxSelfClosingElement(node) && node.attributes.properties.length === 0)

type Kind = 'empty' | 'fixed' | 'value'

const branches = (expr: ts.Expression): ts.Expression[] => {
  const inner = unwrap(expr)
  if (ts.isConditionalExpression(inner))
    return [...branches(inner.whenTrue), ...branches(inner.whenFalse)]
  if (ts.isBinaryExpression(inner)) {
    const op = inner.operatorToken.kind
    if (op === ts.SyntaxKind.AmpersandAmpersandToken)
      return [...branches(inner.right), ts.factory.createNull()]
    if (op === ts.SyntaxKind.QuestionQuestionToken || op === ts.SyntaxKind.BarBarToken)
      return [...branches(inner.left), ...branches(inner.right)]
  }
  return [inner]
}

const kindOf = (inner: ts.Expression): Kind => {
  if (isEmpty(inner)) return 'empty'
  if (ts.isStringLiteralLike(inner)) return 'fixed'
  if ((ts.isJsxElement(inner) || ts.isJsxFragment(inner)) && isStaticJsx(inner)) return 'fixed'
  return 'value'
}

const fixedText = (inner: ts.Expression): string =>
  ts.isStringLiteralLike(inner) ? inner.text : inner.getText()

export function classifySummary(expr: ts.Expression | undefined): Summary {
  if (!expr) return 'missing'
  const parts = branches(expr)
  const kinds = parts.map(kindOf)
  if (kinds.includes('value')) return 'value'
  const fixed = new Set(parts.filter((_, i) => kinds[i] === 'fixed').map(fixedText))
  if (fixed.size === 0) return 'missing'
  if (fixed.size === 1) return kinds.includes('empty') ? 'blank' : 'fixed'
  return 'value'
}

const lineOf = (sf: ts.SourceFile, node: ts.Node) =>
  sf.getLineAndCharacterOfPosition(node.getStart(sf)).line + 1

const sectionName = (sf: ts.SourceFile, expr: ts.Expression | undefined): string | undefined => {
  if (!expr) return undefined
  const inner = unwrap(expr)
  if (ts.isStringLiteralLike(inner)) return inner.text
  if (ts.isTemplateExpression(inner)) return `${inner.head.text}*`
  return inner.getText(sf)
}

const verdict = (section: string, summary: Summary): string | null => {
  if (RECORD_SECTION.test(section)) return null
  if (summary === 'missing') return `section "${section}" starts collapsed with no meta summary`
  if (summary === 'fixed')
    return `section "${section}" starts collapsed with fixed text as its meta summary`
  if (summary === 'blank')
    return `section "${section}" starts collapsed with a meta summary that is empty in one state`
  return null
}

function fromObject(sf: ts.SourceFile, node: ts.ObjectLiteralExpression): Finding | null {
  if (node.properties.some(ts.isSpreadAssignment)) return null
  const props = new Map<string, ts.ObjectLiteralElementLike>()
  for (const p of node.properties) if (p.name) props.set(p.name.getText(sf), p)
  const collapsible = props.get('collapsible')
  if (!collapsible || !ts.isPropertyAssignment(collapsible)) return null
  if (!mayStartClosed(collapsible.initializer)) return null
  const id = props.get('id')
  const title = props.get('title')
  const section =
    (id && ts.isPropertyAssignment(id) ? sectionName(sf, id.initializer) : undefined) ??
    (title && ts.isPropertyAssignment(title) ? sectionName(sf, title.initializer) : undefined) ??
    'unnamed'
  const meta = props.get('meta')
  const summary: Summary = !meta
    ? 'missing'
    : ts.isPropertyAssignment(meta)
      ? classifySummary(meta.initializer)
      : 'value'
  const what = verdict(section, summary)
  return what ? { section, what, line: lineOf(sf, collapsible) } : null
}

const attributeValue = (attr: ts.JsxAttribute | undefined): ts.Expression | undefined => {
  const init = attr?.initializer
  if (!init) return undefined
  if (ts.isStringLiteral(init)) return init
  if (ts.isJsxExpression(init)) return init.expression
  return init
}

function fromJsx(sf: ts.SourceFile, head: ts.JsxOpeningLikeElement): Finding | null {
  const attrs = new Map<string, ts.JsxAttribute>()
  for (const a of head.attributes.properties)
    if (ts.isJsxAttribute(a)) attrs.set(a.name.getText(sf), a)
  if (head.attributes.properties.some(ts.isJsxSpreadAttribute) && !attrs.has('meta')) return null
  const collapsible = attributeValue(attrs.get('collapsible'))
  if (!collapsible || !mayStartClosed(collapsible)) return null
  const section =
    sectionName(sf, attributeValue(attrs.get('id'))) ??
    sectionName(sf, attributeValue(attrs.get('title'))) ??
    'unnamed'
  const meta = attrs.get('meta')
  const metaValue = attributeValue(meta)
  const summary: Summary = !meta ? 'missing' : !metaValue ? 'fixed' : classifySummary(metaValue)
  const what = verdict(section, summary)
  return what
    ? { section, what: `<${head.tagName.getText(sf)}> ${what}`, line: lineOf(sf, head) }
    : null
}

export function collapsedWithoutSummary(source: string): Finding[] {
  const sf = ts.createSourceFile('x.tsx', source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX)
  const found: Finding[] = []
  const visit = (node: ts.Node): void => {
    const hit = ts.isObjectLiteralExpression(node)
      ? fromObject(sf, node)
      : ts.isJsxSelfClosingElement(node) || ts.isJsxOpeningElement(node)
        ? fromJsx(sf, node)
        : null
    if (hit) found.push(hit)
    ts.forEachChild(node, visit)
  }
  visit(sf)
  return found
}

export const MAY_COLLAPSE = /collapsible/

export function findings(source: string, file: string): { line: number; what: string }[] {
  void file
  return MAY_COLLAPSE.test(source)
    ? collapsedWithoutSummary(source).map((f) => ({ line: f.line, what: f.what }))
    : []
}
