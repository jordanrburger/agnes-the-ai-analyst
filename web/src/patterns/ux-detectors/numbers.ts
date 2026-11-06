import ts from 'typescript'

export const SCANNED = ['routes', 'features', 'chrome', 'api']

export const FILES = /\.tsx?$/
export const PRINCIPLE = 'numbers'

export const RAW_METHODS = new Set(['toFixed', 'toLocaleString'])

export function rawNumberFormats(source: string): number[] {
  const sf = ts.createSourceFile(
    'file.tsx',
    source,
    ts.ScriptTarget.Latest,
    true,
    ts.ScriptKind.TSX,
  )
  const lines: number[] = []
  const visit = (node: ts.Node): void => {
    const raw =
      (ts.isCallExpression(node) &&
        ts.isPropertyAccessExpression(node.expression) &&
        RAW_METHODS.has(node.expression.name.text)) ||
      (ts.isNewExpression(node) && node.expression.getText(sf) === 'Intl.NumberFormat')
    if (raw) lines.push(sf.getLineAndCharacterOfPosition(node.getStart(sf)).line + 1)
    ts.forEachChild(node, visit)
  }
  visit(sf)
  return lines
}

export function findings(source: string, file: string): { line: number; what: string }[] {
  void file
  return (/toFixed|toLocaleString|NumberFormat/.test(source) ? rawNumberFormats(source) : []).map(
    (line) => ({ line, what: 'a number formatted by hand, not by numberFormat' }),
  )
}
