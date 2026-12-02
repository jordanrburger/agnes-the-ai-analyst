import ts from 'typescript'

export const SCANNED = ['routes', 'features']

export const FILES = /\.tsx?$/
export const PRINCIPLE = 'mutation-feedback'

export const TOAST = /^(toast|\w*Toast)$/

export const MUTATION_CALL = /\buseMutation\s*[<(]/

export const NOT_SUCCESS = new Set(['error', 'warning'])

export const VAGUE_SUCCESS = new Set(['Saved', 'Saved.', 'Changes saved.', 'Updated.'])

const FAILURE_TONES = new Set(['error', 'warning', 'warn', 'danger'])

const SUCCESS_HELPER = /^(on)?([Ss]ave|[Cc]ommit|[Ss]ubmit)(?![a-z])|(Text|Toast|Copy|Message)$/

const SUCCESS_SINK = /^(on)?([Ss]aved?|[Cc]ommit|[Ss]ubmit)(?![a-z])/

const MESSAGE_SETTER = /^set\w*Message$/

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

function calleeName(call: ts.CallExpression): string | null {
  const callee = call.expression
  if (ts.isIdentifier(callee)) return callee.text
  return ts.isPropertyAccessExpression(callee) ? callee.name.text : null
}

function returnedTexts(fn: ts.SignatureDeclaration): ts.Expression[] {
  if (ts.isArrowFunction(fn) && !ts.isBlock(fn.body)) return shownTexts(fn.body)
  const found: ts.Expression[] = []
  const walk = (node: ts.Node): void => {
    if (ts.isFunctionLike(node)) return
    if (ts.isReturnStatement(node) && node.expression) found.push(...shownTexts(node.expression))
    ts.forEachChild(node, walk)
  }
  const body = 'body' in fn ? fn.body : undefined
  if (body) ts.forEachChild(body, walk)
  return found
}

function shownTexts(node: ts.Expression): ts.Expression[] {
  if (ts.isStringLiteralLike(node)) return [node]
  if (ts.isConditionalExpression(node))
    return [...shownTexts(node.whenTrue), ...shownTexts(node.whenFalse)]
  if (ts.isBinaryExpression(node))
    return [ts.SyntaxKind.QuestionQuestionToken, ts.SyntaxKind.BarBarToken].includes(
      node.operatorToken.kind,
    )
      ? [...shownTexts(node.left), ...shownTexts(node.right)]
      : node.operatorToken.kind === ts.SyntaxKind.AmpersandAmpersandToken
        ? shownTexts(node.right)
        : []
  if (
    ts.isParenthesizedExpression(node) ||
    ts.isAsExpression(node) ||
    ts.isSatisfiesExpression(node) ||
    ts.isNonNullExpression(node)
  )
    return shownTexts(node.expression)
  if (ts.isArrowFunction(node) || ts.isFunctionExpression(node)) return returnedTexts(node)
  return []
}

function literalValue(
  object: ts.ObjectLiteralExpression,
  name: string,
  sf: ts.SourceFile,
): string | undefined {
  const prop = property(object, name, sf)
  if (!prop || !ts.isPropertyAssignment(prop)) return undefined
  const value = prop.initializer
  if (ts.isStringLiteralLike(value)) return value.text
  if (value.kind === ts.SyntaxKind.TrueKeyword) return 'true'
  if (value.kind === ts.SyntaxKind.FalseKeyword) return 'false'
  return undefined
}

function messageTexts(
  object: ts.ObjectLiteralExpression,
  sf: ts.SourceFile,
  setter: boolean,
): ts.Expression[] {
  const ok = literalValue(object, 'ok', sf)
  const tone = literalValue(object, 'tone', sf)
  if (ok === 'false' || (tone !== undefined && FAILURE_TONES.has(tone))) return []
  if (!setter && ok !== 'true') return []
  const text = property(object, 'text', sf)
  return text && ts.isPropertyAssignment(text) ? shownTexts(text.initializer) : []
}

function toastTexts(call: ts.CallExpression): ts.Expression[] {
  const callee = call.expression
  const method = ts.isPropertyAccessExpression(callee) ? callee.name.text : null
  const base = ts.isPropertyAccessExpression(callee) ? callee.expression : callee
  if (!ts.isIdentifier(base) || !TOAST.test(base.text)) return []
  if (method !== null && method !== 'success') return []
  const [text, tone] = call.arguments
  if (tone !== undefined && ts.isStringLiteralLike(tone) && tone.text !== 'success') return []
  return text ? shownTexts(text) : []
}

function helperName(node: ts.Node, sf: ts.SourceFile): string | null {
  if (ts.isFunctionDeclaration(node) || ts.isMethodDeclaration(node))
    return node.name?.getText(sf) ?? null
  const parent = node.parent
  if (
    (ts.isArrowFunction(node) || ts.isFunctionExpression(node)) &&
    (ts.isVariableDeclaration(parent) || ts.isPropertyAssignment(parent)) &&
    parent.initializer === node
  )
    return parent.name.getText(sf)
  return null
}

function successTexts(node: ts.Node, sf: ts.SourceFile): ts.Expression[] {
  if (
    ts.isPropertyAssignment(node) &&
    node.name.getText(sf) === 'success' &&
    ts.isObjectLiteralExpression(node.parent) &&
    ts.isPropertyAssignment(node.parent.parent) &&
    node.parent.parent.name.getText(sf) === 'meta'
  )
    return shownTexts(node.initializer)
  if (ts.isCallExpression(node)) {
    const name = calleeName(node) ?? ''
    const setter = MESSAGE_SETTER.test(name)
    const sink = SUCCESS_SINK.test(name)
    return [
      ...toastTexts(node),
      ...(sink ? node.arguments.flatMap(shownTexts) : []),
      ...node.arguments.flatMap((arg) =>
        ts.isObjectLiteralExpression(arg) ? messageTexts(arg, sf, setter) : [],
      ),
    ]
  }
  if (ts.isFunctionLike(node)) {
    const name = helperName(node, sf)
    return name && SUCCESS_HELPER.test(name) ? returnedTexts(node) : []
  }
  return []
}

export function vagueSuccessTexts(source: string, jsx = true): number[] {
  const sf = ts.createSourceFile(
    jsx ? 'file.tsx' : 'file.ts',
    source,
    ts.ScriptTarget.Latest,
    true,
    jsx ? ts.ScriptKind.TSX : ts.ScriptKind.TS,
  )
  const lines = new Set<number>()
  const visit = (node: ts.Node): void => {
    for (const text of successTexts(node, sf))
      if (ts.isStringLiteralLike(text) && VAGUE_SUCCESS.has(text.text.trim()))
        lines.add(sf.getLineAndCharacterOfPosition(text.getStart(sf)).line + 1)
    ts.forEachChild(node, visit)
  }
  visit(sf)
  return [...lines].sort((a, b) => a - b)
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
  const jsx = file.endsWith('.tsx')
  return [
    ...(MUTATION_CALL.test(source) ? silentMutations(source, jsx) : []).map((line) => ({
      line,
      what: 'a mutation that declares no success feedback',
    })),
    ...vagueSuccessTexts(source, jsx).map((line) => ({
      line,
      what: 'a success message that does not name what was saved',
    })),
  ]
}
