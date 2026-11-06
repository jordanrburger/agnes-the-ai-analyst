import ts from 'typescript'

export const SCANNED = ['routes', 'features']

export const FILES = /\.tsx?$/
export const PRINCIPLE = 'dates'

export const DATE_ONLY_METHODS = new Set(['toLocaleDateString', 'toLocaleTimeString'])

export const DATE_FORMATTERS = new Set(['DateTimeFormat', 'RelativeTimeFormat'])

export const DATE_OPTION_KEYS = new Set([
  'dateStyle',
  'timeStyle',
  'year',
  'month',
  'day',
  'weekday',
  'hour',
  'minute',
  'second',
  'timeZone',
  'timeZoneName',
  'hour12',
])

export const DATE_LIKE_NAME = /(date|time|stamp|when|_at$|At$)/i

export const HELPER_NAME =
  /^(?:(?:fmt|format)(?:Date|DateTime|Time|Day|When|Utc|Timestamp|Relative|Ago)\w*|relativeTime\w*|timeAgo\w*|shortTime\w*)$/i

export interface Offender {
  what: string
  line: number
}

export function receiverIsDate(expr: ts.Expression): boolean {
  if (ts.isNewExpression(expr)) return expr.expression.getText() === 'Date'
  if (ts.isParenthesizedExpression(expr)) return receiverIsDate(expr.expression)
  if (ts.isIdentifier(expr)) return DATE_LIKE_NAME.test(expr.text)
  if (ts.isPropertyAccessExpression(expr)) return DATE_LIKE_NAME.test(expr.name.text)
  if (ts.isCallExpression(expr)) return /(date|parse)/i.test(expr.expression.getText())
  return false
}

export function hasDateOptions(args: ts.NodeArray<ts.Expression>): boolean {
  return args.some(
    (arg) =>
      ts.isObjectLiteralExpression(arg) &&
      arg.properties.some((p) => p.name !== undefined && DATE_OPTION_KEYS.has(p.name.getText())),
  )
}

export function localDateFormatting(source: string): Offender[] {
  const sf = ts.createSourceFile(
    'file.tsx',
    source,
    ts.ScriptTarget.Latest,
    true,
    ts.ScriptKind.TSX,
  )
  const offenders: Offender[] = []
  const at = (node: ts.Node) => sf.getLineAndCharacterOfPosition(node.getStart(sf)).line + 1
  const visit = (node: ts.Node): void => {
    if (ts.isCallExpression(node) && ts.isPropertyAccessExpression(node.expression)) {
      const method = node.expression.name.text
      if (DATE_ONLY_METHODS.has(method)) offenders.push({ what: method, line: at(node) })
      else if (
        method === 'toLocaleString' &&
        (receiverIsDate(node.expression.expression) || hasDateOptions(node.arguments))
      )
        offenders.push({ what: method, line: at(node) })
    }
    if (
      ts.isPropertyAccessExpression(node) &&
      node.expression.getText(sf) === 'Intl' &&
      DATE_FORMATTERS.has(node.name.text)
    )
      offenders.push({ what: `Intl.${node.name.text}`, line: at(node) })
    if (
      (ts.isFunctionDeclaration(node) || ts.isVariableDeclaration(node)) &&
      node.name &&
      ts.isIdentifier(node.name) &&
      HELPER_NAME.test(node.name.text) &&
      (ts.isFunctionDeclaration(node) ||
        (node.initializer !== undefined &&
          (ts.isArrowFunction(node.initializer) || ts.isFunctionExpression(node.initializer))))
    )
      offenders.push({ what: `helper ${node.name.text}`, line: at(node) })
    ts.forEachChild(node, visit)
  }
  visit(sf)
  return offenders
}

export const MAY_FORMAT_DATES = /toLocale|Intl|fmt|format|relativeTime|timeAgo|shortTime/i

export function findings(source: string, file: string): { line: number; what: string }[] {
  void file
  return (MAY_FORMAT_DATES.test(source) ? localDateFormatting(source) : []).map((o) => ({
    line: o.line,
    what: o.what,
  }))
}
