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
const SENDS_DELETE = /\.DELETE\(|['"`]DELETE['"`]/
const WRAPPERS = new Set(['mutationFn', 'method'])
const CONFIRMS = /\b(ConfirmAction|ConnectionCard|confirmTitle|submitConfirm)\b/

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

export function triggers(
  source: string,
  imported: { names: string[]; destructive: Set<string> }[],
): string[] {
  if (destructiveNames(source).size > 0 && SENDS_DELETE.test(source)) return ['DELETE']
  const found = new Set<string>()
  for (const { names, destructive } of imported)
    for (const name of destructive) {
      if (names.includes(name) || new RegExp(`\\.${name}\\b`).test(source)) found.add(name)
    }
  return [...found].sort()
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
    if (!file.endsWith('.tsx') || CONFIRMS.test(source)) continue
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
    expect(triggers("const go = () => api.DELETE('/api/x')", [])).toEqual(['DELETE'])
  })
})

describe('destructive-confirms: web/src routes and features', () => {
  it('every component that deletes asks first, or its file is exempted with a reason', () => {
    const listed = exemptions()
    const missing = [...unconfirmedFiles()].flatMap(([file, names]) =>
      file in listed
        ? []
        : [
            `${file}: triggers ${names.join(', ')} without a ConfirmAction. Ask first with ConfirmAction, naming the object and what is lost — see docs/ux-principles/${PRINCIPLE}.md. Only an action with an Undo toast, one the person reverses in place, or a cleanup the person did not start may be added to web/ux-exemptions.json.`,
          ],
    )
    expect(missing).toEqual([])
  })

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
  })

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
