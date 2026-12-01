import ts from 'typescript'

export const SCANNED = ['routes', 'features']

export const FILES = /\.tsx?$/
export const PRINCIPLE = 'mutation-feedback'

export const TOAST = /^(toast|\w*Toast)$/

export const MUTATION_CALL = /\buseMutation\s*[<(]/

export const NOT_SUCCESS = new Set(['error', 'warning'])

export function property(
  object: ts.ObjectLiteralExpression,
  name: string,
  sf: ts.SourceFile,
): ts.ObjectLiteralElementLike | undefined {
  return object.properties.find((p) => p.name?.getText(sf) === name)
}

export function toasts(node: ts.Node): boolean {
  if (ts.isCallExpression(node)) {
    const callee = node.expression
    const method = ts.isPropertyAccessExpression(callee) ? callee.name.text : null
    const base = ts.isPropertyAccessExpression(callee) ? callee.expression : callee
    const tone = node.arguments[1]
    const failure =
      (method !== null && NOT_SUCCESS.has(method)) ||
      (tone !== undefined && ts.isStringLiteralLike(tone) && NOT_SUCCESS.has(tone.text))
    if (ts.isIdentifier(base) && TOAST.test(base.text) && !failure) return true
  }
  return ts.forEachChild(node, toasts) ?? false
}

export function declaresSuccess(options: ts.ObjectLiteralExpression, sf: ts.SourceFile): boolean {
  const meta = property(options, 'meta', sf)
  if (
    meta &&
    ts.isPropertyAssignment(meta) &&
    ts.isObjectLiteralExpression(meta.initializer) &&
    property(meta.initializer, 'success', sf)
  )
    return true
  const onSuccess = property(options, 'onSuccess', sf)
  return onSuccess !== undefined && toasts(onSuccess)
}

export function silentMutations(source: string, jsx = true): number[] {
  const sf = ts.createSourceFile(
    jsx ? 'file.tsx' : 'file.ts',
    source,
    ts.ScriptTarget.Latest,
    true,
    jsx ? ts.ScriptKind.TSX : ts.ScriptKind.TS,
  )
  const lines: number[] = []
  const visit = (node: ts.Node): void => {
    if (
      ts.isCallExpression(node) &&
      ts.isIdentifier(node.expression) &&
      node.expression.text === 'useMutation'
    ) {
      const [options] = node.arguments
      if (!options || !ts.isObjectLiteralExpression(options) || !declaresSuccess(options, sf))
        lines.push(sf.getLineAndCharacterOfPosition(node.getStart(sf)).line + 1)
    }
    ts.forEachChild(node, visit)
  }
  visit(sf)
  return lines
}

export function findings(source: string, file: string): { line: number; what: string }[] {
  void file
  return (MUTATION_CALL.test(source) ? silentMutations(source, file.endsWith('.tsx')) : []).map(
    (line) => ({ line, what: 'a mutation that declares no success feedback' }),
  )
}
