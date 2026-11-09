import ts from 'typescript'

export const SCANNED = ['']
export const FILES = /\.tsx?$/
export const PRINCIPLE = 'plurals'

export const WORD_NAME = /^(one|many|other|singular|plural|noun|word)s?$/i

export const COMPARISON = new Set([
  ts.SyntaxKind.EqualsEqualsEqualsToken,
  ts.SyntaxKind.EqualsEqualsToken,
  ts.SyntaxKind.ExclamationEqualsEqualsToken,
  ts.SyntaxKind.ExclamationEqualsToken,
])

export const NEGATED = new Set([
  ts.SyntaxKind.ExclamationEqualsEqualsToken,
  ts.SyntaxKind.ExclamationEqualsToken,
])

export function unwrap(expr: ts.Expression): ts.Expression {
  return ts.isParenthesizedExpression(expr) ? unwrap(expr.expression) : expr
}

export function isOne(expr: ts.Expression): boolean {
  const e = unwrap(expr)
  return ts.isNumericLiteral(e) && e.text === '1'
}

export const COUNTED_ONE = /(^|[^\w.])1 [A-Za-z]/

export const NUMBER_WORDS = new Set([
  'is are',
  'was were',
  'has have',
  'it them',
  'it they',
  'its their',
  'this these',
  'that those',
  'person people',
])

export function pluralPair(a: string, b: string): boolean {
  const [x, y] = [a.toLowerCase(), b.toLowerCase()]
  if (x === y) return true
  const [short, long] = x.length <= y.length ? [x, y] : [y, x]
  return (
    long === `${short}s` ||
    long === `${short}es` ||
    (short.endsWith('y') && long === `${short.slice(0, -1)}ies`) ||
    NUMBER_WORDS.has(`${x} ${y}`) ||
    NUMBER_WORDS.has(`${y} ${x}`)
  )
}

export function pluralVariants(one: string, other: string): boolean {
  if (one === other) return false
  const words = (s: string) => s.split(/\s+/).map((w) => w.replace(/[.,:;!?]+$/, ''))
  const [a, b] = [words(one), words(other)]
  return a.length === b.length && a.every((w, i) => pluralPair(w, b[i] ?? ''))
}

export function wordName(e: ts.Expression): boolean {
  if (ts.isIdentifier(e)) return WORD_NAME.test(e.text)
  if (ts.isPropertyAccessExpression(e)) return WORD_NAME.test(e.name.text)
  return false
}

export function literalText(e: ts.Expression): string | null {
  if (ts.isStringLiteralLike(e)) return e.text
  if (ts.isTemplateExpression(e))
    return [e.head.text, ...e.templateSpans.map((s) => s.literal.text)].join(' ')
  return null
}

export function pickedWords(one: ts.Expression, other: ts.Expression): boolean {
  const [x, y] = [unwrap(one), unwrap(other)]
  if (wordName(x) || wordName(y))
    return (wordName(x) || ts.isStringLiteralLike(x)) && (wordName(y) || ts.isStringLiteralLike(y))
  if (ts.isStringLiteralLike(x) && ts.isStringLiteralLike(y))
    return pluralVariants(x.text, y.text) || COUNTED_ONE.test(x.text)
  const [tx, ty] = [literalText(x), literalText(y)]
  if (tx === null || ty === null) return false
  return COUNTED_ONE.test(tx) || COUNTED_ONE.test(ty)
}

export function manualPlurals(source: string): number[] {
  const sf = ts.createSourceFile(
    'file.tsx',
    source,
    ts.ScriptTarget.Latest,
    true,
    ts.ScriptKind.TSX,
  )
  const lines: number[] = []
  const visit = (node: ts.Node): void => {
    if (ts.isConditionalExpression(node)) {
      const test = unwrap(node.condition)
      if (
        ts.isBinaryExpression(test) &&
        COMPARISON.has(test.operatorToken.kind) &&
        (isOne(test.left) || isOne(test.right)) &&
        (NEGATED.has(test.operatorToken.kind)
          ? pickedWords(node.whenFalse, node.whenTrue)
          : pickedWords(node.whenTrue, node.whenFalse))
      )
        lines.push(sf.getLineAndCharacterOfPosition(node.getStart(sf)).line + 1)
    }
    ts.forEachChild(node, visit)
  }
  visit(sf)
  return lines
}

export function findings(source: string, file: string): { line: number; what: string }[] {
  void file
  return (/[!=]=/.test(source) ? manualPlurals(source) : []).map((line) => ({
    line,
    what: 'a plural picked by hand, not by pluralize',
  }))
}
