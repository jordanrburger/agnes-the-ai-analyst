import { existsSync, readFileSync } from 'node:fs'
import { dirname, join, resolve } from 'node:path'
import ts from 'typescript'

export const SCANNED = ['routes', 'features']

export const FILES = /\.tsx?$/
export const PRINCIPLE = 'destructive-confirms'

export const SENDS_DELETE = /\.DELETE\(|['"`]DELETE['"`]|\birreversible\(/

export const WRAPPERS = new Set(['mutationFn', 'method'])

export function parse(source: string, jsx = true): ts.SourceFile {
  return ts.createSourceFile(
    jsx ? 'file.tsx' : 'file.ts',
    source,
    ts.ScriptTarget.Latest,
    true,
    jsx ? ts.ScriptKind.TSX : ts.ScriptKind.TS,
  )
}

export function isDeleteCall(node: ts.Node): boolean {
  if (ts.isCallExpression(node)) {
    const callee = node.expression
    if (ts.isPropertyAccessExpression(callee) && callee.name.text === 'DELETE') return true
    if (ts.isIdentifier(callee) && callee.text === 'irreversible') return true
  }
  return (
    ts.isPropertyAssignment(node) &&
    node.name.getText() === 'method' &&
    ts.isStringLiteralLike(node.initializer) &&
    node.initializer.text === 'DELETE'
  )
}

export function nameOf(node: ts.Node): string | undefined {
  if (
    (ts.isPropertyAssignment(node) ||
      ts.isMethodDeclaration(node) ||
      ts.isFunctionDeclaration(node) ||
      ts.isVariableDeclaration(node)) &&
    node.name &&
    ts.isIdentifier(node.name)
  )
    return node.name.text
  return undefined
}

export function destructiveNames(source: string, jsx = true): Set<string> {
  const sf = parse(source, jsx)
  const names = new Set<string>()
  const visit = (node: ts.Node): void => {
    if (isDeleteCall(node))
      for (let up: ts.Node | undefined = node.parent; up; up = up.parent) {
        const name = nameOf(up)
        if (name && !WRAPPERS.has(name)) {
          names.add(name)
          break
        }
      }
    ts.forEachChild(node, visit)
  }
  visit(sf)
  return names
}

export function importsOf(source: string): { specifier: string; names: string[] }[] {
  return parse(source).statements.flatMap((statement) => {
    if (!ts.isImportDeclaration(statement) || !ts.isStringLiteral(statement.moduleSpecifier))
      return []
    const bindings = statement.importClause?.namedBindings
    const names =
      bindings && ts.isNamedImports(bindings)
        ? bindings.elements.map((el) => (el.propertyName ?? el.name).text)
        : []
    return [{ specifier: statement.moduleSpecifier.text, names }]
  })
}

export const API_RECEIVER = /^(client|api)$|(Client|Api)$/

export const STRUCTURAL = /<\w*ConnectionCard\b|\bconfirmTitle\b|\bsubmitConfirm\b/

export function destructiveCalls(
  sf: ts.SourceFile,
  local: Set<string>,
  imported: { names: string[]; destructive: Set<string> }[],
): { name: string; node: ts.Node }[] {
  const calls: { name: string; node: ts.Node }[] = []
  const importedNames = new Set(imported.flatMap(({ destructive }) => [...destructive]))
  const visit = (node: ts.Node): void => {
    if (ts.isPropertyAccessExpression(node) && importedNames.has(node.name.text)) {
      const called = ts.isCallExpression(node.parent) && node.parent.expression === node
      if (called || API_RECEIVER.test(node.expression.getText(sf)))
        calls.push({ name: node.name.text, node })
    }
    if (isDeleteCall(node))
      for (let up: ts.Node | undefined = node.parent; up; up = up.parent) {
        const name = nameOf(up)
        if (name && !WRAPPERS.has(name) && local.has(name)) {
          calls.push({ name, node })
          break
        }
      }
    ts.forEachChild(node, visit)
  }
  visit(sf)
  return calls
}

export function baseName(expr: ts.Expression): string | undefined {
  if (ts.isIdentifier(expr)) return expr.text
  if (ts.isPropertyAccessExpression(expr)) return baseName(expr.expression)
  if (ts.isNonNullExpression(expr) || ts.isParenthesizedExpression(expr))
    return baseName(expr.expression)
  return undefined
}

export function identifiersIn(node: ts.Node, into: Set<string>, methods: Set<string>): void {
  const root =
    ts.isJsxExpression(node) && node.expression
      ? node.expression
      : ts.isJsxAttribute(node) && node.initializer && ts.isJsxExpression(node.initializer)
        ? node.initializer.expression
        : undefined
  if (root && ts.isIdentifier(root)) into.add(root.text)
  const visit = (child: ts.Node): void => {
    if (ts.isCallExpression(child)) {
      const name = baseName(child.expression)
      if (name) into.add(name)
      if (ts.isPropertyAccessExpression(child.expression)) methods.add(child.expression.name.text)
    }
    ts.forEachChild(child, visit)
  }
  visit(node)
}

export function confirmRoots(sf: ts.SourceFile): { attrs: ts.Node[]; reachable: Set<string> } {
  const attrs: ts.Node[] = []
  const declarations = new Map<string, ts.Node[]>()
  const methodCalls = new Map<string, ts.Node[]>()
  const visit = (node: ts.Node): void => {
    const head = ts.isJsxElement(node)
      ? node.openingElement
      : ts.isJsxSelfClosingElement(node)
        ? node
        : undefined
    if (head && head.tagName.getText(sf) === 'ConfirmAction')
      for (const attr of head.attributes.properties)
        if (ts.isJsxAttribute(attr) && attr.name.getText(sf) === 'onConfirm' && attr.initializer)
          attrs.push(attr.initializer)
    const name = ts.isJsxAttribute(node) ? node.name.getText(sf) : nameOf(node)
    if (name) declarations.set(name, [...(declarations.get(name) ?? []), node])
    if (ts.isCallExpression(node) && ts.isPropertyAccessExpression(node.expression)) {
      const method = node.expression.name.text
      methodCalls.set(method, [...(methodCalls.get(method) ?? []), node])
    }
    ts.forEachChild(node, visit)
  }
  visit(sf)
  const close = (
    trusted: Set<string> | undefined,
  ): { names: Set<string>; methods: Set<string> } => {
    const names = new Set<string>()
    const methods = new Set<string>()
    for (const attr of attrs) identifiersIn(attr, names, methods)
    for (let grew = true; grew;) {
      grew = false
      const follow = [...names, ...[...methods].filter((m) => !trusted || trusted.has(m))]
      for (const name of follow)
        for (const decl of declarations.get(name) ?? []) {
          const before = names.size + methods.size
          identifiersIn(decl, names, methods)
          if (names.size + methods.size > before) grew = true
        }
    }
    return { names, methods }
  }
  const strict = close(new Set())
  const within = (node: ts.Node): boolean => {
    for (let up: ts.Node | undefined = node; up; up = up.parent) {
      if (attrs.includes(up)) return true
      const name = nameOf(up)
      if (name && strict.names.has(name)) return true
    }
    return false
  }
  const trusted = new Set(
    [...close(undefined).methods].filter((m) => (methodCalls.get(m) ?? []).every(within)),
  )
  const { names } = close(trusted)
  return { attrs, reachable: new Set([...names, ...trusted]) }
}

export function triggers(
  source: string,
  imported: { names: string[]; destructive: Set<string> }[],
): string[] {
  const sf = parse(source)
  const local = SENDS_DELETE.test(source) ? destructiveNames(source) : new Set<string>()
  const calls = destructiveCalls(sf, local, imported)
  if (calls.length === 0 || STRUCTURAL.test(source)) return []
  const { attrs, reachable } = confirmRoots(sf)
  const confirmed = (node: ts.Node): boolean => {
    for (let up: ts.Node | undefined = node; up; up = up.parent) {
      if (attrs.includes(up)) return true
      const name = nameOf(up)
      if (name && reachable.has(name)) return true
    }
    return false
  }
  return [...new Set(calls.filter((c) => !confirmed(c.node)).map((c) => c.name))].sort()
}

export function resolveImport(from: string, specifier: string): string | undefined {
  if (!specifier.startsWith('.')) return undefined
  const base = resolve(dirname(from), specifier)
  return [`${base}.ts`, `${base}.tsx`, join(base, 'index.ts'), join(base, 'index.tsx')].find(
    existsSync,
  )
}

export function findings(source: string, file: string): { line: number; what: string }[] {
  if (!file.endsWith('.tsx')) return []
  const imported = importsOf(source).flatMap(({ specifier, names }) => {
    const target = resolveImport(file, specifier)
    if (!target) return []
    const text = readFileSync(target, 'utf8')
    return SENDS_DELETE.test(text)
      ? [{ names, destructive: destructiveNames(text, target.endsWith('.tsx')) }]
      : []
  })
  return triggers(source, imported).map((name) => ({
    line: 0,
    what: `${name}() deletes with no confirm`,
  }))
}
