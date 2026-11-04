import { existsSync, readFileSync, readdirSync, statSync } from 'node:fs'
import { dirname, join, relative, resolve } from 'node:path'
import ts from 'typescript'
import { describe, expect, it } from 'vitest'

const SRC = join(__dirname, '..')
const EXEMPTIONS = join(SRC, '..', 'ux-exemptions.json')
const SCANNED = ['routes', 'features']
const PRINCIPLE = 'destructive-confirms'
const KINDS = ['undo', 'reversible', 'internal', 'delegated', 'debt']
const DEBT_CEILING = 0
const SENDS_DELETE = /\.DELETE\(|['"`]DELETE['"`]|\birreversible\(/
const WRAPPERS = new Set(['mutationFn', 'method'])

interface Exemption {
  kind: string
  reason: string
}

function sourceFiles(dir: string): string[] {
  if (!existsSync(dir)) return []
  return readdirSync(dir).flatMap((name) => {
    const full = join(dir, name)
    if (statSync(full).isDirectory()) return sourceFiles(full)
    return /\.tsx?$/.test(name) && !/\.(test|stories)\.tsx?$/.test(name) ? [full] : []
  })
}

function parse(source: string, jsx = true): ts.SourceFile {
  return ts.createSourceFile(
    jsx ? 'file.tsx' : 'file.ts',
    source,
    ts.ScriptTarget.Latest,
    true,
    jsx ? ts.ScriptKind.TSX : ts.ScriptKind.TS,
  )
}

function isDeleteCall(node: ts.Node): boolean {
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

function nameOf(node: ts.Node): string | undefined {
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

const API_RECEIVER = /^(client|api)$|(Client|Api)$/
const STRUCTURAL = /<\w*ConnectionCard\b|\bconfirmTitle\b|\bsubmitConfirm\b/

function destructiveCalls(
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

function baseName(expr: ts.Expression): string | undefined {
  if (ts.isIdentifier(expr)) return expr.text
  if (ts.isPropertyAccessExpression(expr)) return baseName(expr.expression)
  if (ts.isNonNullExpression(expr) || ts.isParenthesizedExpression(expr))
    return baseName(expr.expression)
  return undefined
}

function identifiersIn(node: ts.Node, into: Set<string>, methods: Set<string>): void {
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

function confirmRoots(sf: ts.SourceFile): { attrs: ts.Node[]; reachable: Set<string> } {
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

function resolveImport(from: string, specifier: string): string | undefined {
  if (!specifier.startsWith('.')) return undefined
  const base = resolve(dirname(from), specifier)
  return [`${base}.ts`, `${base}.tsx`, join(base, 'index.ts'), join(base, 'index.tsx')].find(
    existsSync,
  )
}

let scanned: Map<string, string[]> | undefined

function unconfirmedFiles(): Map<string, string[]> {
  if (scanned) return scanned
  const files = SCANNED.flatMap((dir) => sourceFiles(join(SRC, dir)))
  const text = new Map(files.map((file) => [file, readFileSync(file, 'utf8')]))
  const destructive = new Map<string, Set<string>>()
  for (const [file, source] of text)
    if (SENDS_DELETE.test(source))
      destructive.set(file, destructiveNames(source, file.endsWith('.tsx')))
  const found = new Map<string, string[]>()
  for (const [file, source] of text) {
    if (!file.endsWith('.tsx')) continue
    const imported = importsOf(source).flatMap(({ specifier, names }) => {
      const target = resolveImport(file, specifier)
      const set = target && destructive.get(target)
      return set ? [{ names, destructive: set }] : []
    })
    const hit = triggers(source, imported)
    if (hit.length > 0) found.set(relative(SRC, file).split('\\').join('/'), hit)
  }
  scanned = found
  return found
}

function exemptions(): Record<string, Exemption> {
  const all = JSON.parse(readFileSync(EXEMPTIONS, 'utf8')) as Record<
    string,
    Record<string, Exemption>
  >
  return all[PRINCIPLE] ?? {}
}

describe('destructive-confirms: detector', () => {
  it('names every function around a DELETE request', () => {
    const source = `export function makeApi(api: A) {
  return {
    remove: (id: string) => unwrap(api.DELETE('/api/x/{id}', { params: { path: { id } } })),
    list: () => unwrap(api.GET('/api/x')),
  }
}`
    const names = destructiveNames(source)
    expect(names.has('remove')).toBe(true)
    expect(names.has('makeApi')).toBe(false)
    expect(names.has('list')).toBe(false)
  })

  it('reads a .ts module with a generic arrow function', () => {
    const source = `const wrap = async <T>(call: Promise<T>): Promise<T> => call
export const make = (api: A) => ({ drop: (id: string) => wrap(api.DELETE('/api/x/{id}')) })`
    expect(destructiveNames(source, false).has('drop')).toBe(true)
  })

  it('counts a raw fetch with method DELETE', () => {
    for (const quote of [`'`, '"', '`']) {
      const source = `export const drop = (id: string) => fetch(url(id), { method: ${quote}DELETE${quote} })`
      expect(SENDS_DELETE.test(source)).toBe(true)
      expect(destructiveNames(source).has('drop')).toBe(true)
    }
  })

  it('flags a component that calls a destructive method of an imported API', () => {
    const imported = [{ names: ['makeApi'], destructive: new Set(['remove']) }]
    expect(triggers('const go = () => client.remove(id)', imported)).toEqual(['remove'])
    expect(
      triggers('const go = () => client.list()', [{ names: [], destructive: new Set(['remove']) }]),
    ).toEqual([])
  })

  it('flags a component that sends the DELETE itself', () => {
    expect(triggers("const go = () => api.DELETE('/api/x')", [])).toEqual(['go'])
  })

  it('counts a POST marked irreversible at its definition', () => {
    const source = `export const make = (api: A) => ({
  purge: (id: string) => irreversible(api.POST('/api/x/{id}/purge')),
  rename: (id: string) => unwrap(api.POST('/api/x/{id}/rename')),
})`
    expect(SENDS_DELETE.test(source)).toBe(true)
    const names = destructiveNames(source, false)
    expect(names.has('purge')).toBe(true)
    expect(names.has('rename')).toBe(false)
    const imported = [{ names: ['make'], destructive: names }]
    expect(triggers('const go = () => client.purge(id)', imported)).toEqual(['purge'])
  })

  it('flags a second destructive action that a ConfirmAction in the same file does not reach', () => {
    const imported = [{ names: [], destructive: new Set(['remove', 'revoke']) }]
    const source = `const A = () => <>
  <ConfirmAction onConfirm={() => client.remove(id)} />
  <Button onClick={() => client.revoke(id)}>Revoke</Button>
</>`
    expect(triggers(source, imported)).toEqual(['revoke'])
  })

  it('follows onConfirm into an action object whose method the mutation calls', () => {
    const imported = [{ names: [], destructive: new Set(['discard']) }]
    const source = `function useActs() {
  const acts = [{ label: 'Discard', submit: () => client.discard(id) }]
  const run = useMutation({ mutationFn: (act) => act.submit() })
  return <ConfirmAction onConfirm={() => run.mutate(asking)} />
}`
    expect(triggers(source, imported)).toEqual([])
  })

  it('does not trust a method name that is also called outside a confirm', () => {
    const imported = [{ names: [], destructive: new Set(['discard']) }]
    const source = `function useActs() {
  const acts = [{ label: 'Discard', submit: () => client.discard(id) }]
  const run = useMutation({ mutationFn: (act) => act.submit() })
  return <>
    <ConfirmAction onConfirm={() => run.mutate(asking)} />
    <Button onClick={() => acts[0].submit()}>Discard now</Button>
  </>
}`
    expect(triggers(source, imported)).toEqual(['discard'])
  })

  it('follows onConfirm through the handler and mutation it calls', () => {
    const imported = [{ names: [], destructive: new Set(['removeSecret', 'disconnect']) }]
    const source = `function Card() {
  const confirm = (kind) => (kind === 'remove' ? client.removeSecret(id) : client.disconnect(id))
  const drop = useMutation({ mutationFn: () => client.removeSecret(other) })
  return <>
    <ConfirmAction onConfirm={() => void confirm(pending)} />
    <ConfirmAction onConfirm={() => drop.mutate()} />
  </>
}`
    expect(triggers(source, imported)).toEqual([])
  })
})

describe('destructive-confirms: web/src routes and features', () => {
  it('every component that deletes asks first, or its file is exempted with a reason', () => {
    const listed = exemptions()
    const missing = [...unconfirmedFiles()].flatMap(([file, names]) =>
      file in listed
        ? []
        : [
            `${file}: triggers ${names.join(', ')} without a ConfirmAction that reaches it. Ask first with ConfirmAction, naming the object and what is lost — see docs/ux-principles/${PRINCIPLE}.md. Only an action with an Undo toast, one the person reverses in place, or a cleanup the person did not start may be added to web/ux-exemptions.json.`,
          ],
    )
    expect(missing).toEqual([])
  }, 30_000)

  it('no exemption outlives its need', () => {
    const unconfirmed = unconfirmedFiles()
    const stale = Object.keys(exemptions()).flatMap((file) => {
      if (!existsSync(join(SRC, file)))
        return [`${file}: the file no longer exists — remove its exemption`]
      return unconfirmed.has(file)
        ? []
        : [`${file}: it now asks first or deletes nothing — remove its exemption`]
    })
    expect(stale).toEqual([])
  }, 30_000)

  it(`every exemption is ${KINDS.join(', ')} and gives a reason`, () => {
    const bad = Object.entries(exemptions()).flatMap(([file, entry]) =>
      KINDS.includes(entry.kind) && entry.reason.trim().length > 10
        ? []
        : [`${file}: needs kind ${KINDS.join(' | ')} and a reason of more than ten characters`],
    )
    expect(bad).toEqual([])
  })

  it('only ever lowers the debt ceiling', () => {
    const debt = Object.values(exemptions()).filter((e) => e.kind === 'debt').length
    expect(debt, 'A new "debt" exemption is not allowed: ask first.').toBeLessThanOrEqual(
      DEBT_CEILING,
    )
    expect(
      debt,
      `Debt fell to ${debt}: lower DEBT_CEILING in web/src/patterns/ux-destructive-confirms.test.ts to ${debt}.`,
    ).toBe(DEBT_CEILING)
  })
})
