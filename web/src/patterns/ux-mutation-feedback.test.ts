import { existsSync, readFileSync, readdirSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'
import ts from 'typescript'
import { describe, expect, it } from 'vitest'

const SRC = join(__dirname, '..')
const EXEMPTIONS = join(SRC, '..', 'ux-exemptions.json')
const SCANNED = ['routes', 'features']
const PRINCIPLE = 'mutation-feedback'
const DEBT_CEILING = 75
const TOAST = /^(toast|\w*Toast)$/
const NOT_SUCCESS = new Set(['error', 'warning'])

interface Exemption {
  kind: string
  reason: string
  count?: number
}

function sourceFiles(dir: string): string[] {
  if (!existsSync(dir)) return []
  return readdirSync(dir).flatMap((name) => {
    const full = join(dir, name)
    if (statSync(full).isDirectory()) return sourceFiles(full)
    return /\.tsx?$/.test(name) && !/\.(test|stories)\.tsx?$/.test(name) ? [full] : []
  })
}

function property(
  object: ts.ObjectLiteralExpression,
  name: string,
  sf: ts.SourceFile,
): ts.ObjectLiteralElementLike | undefined {
  return object.properties.find((p) => p.name?.getText(sf) === name)
}

function toasts(node: ts.Node): boolean {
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

function declaresSuccess(options: ts.ObjectLiteralExpression, sf: ts.SourceFile): boolean {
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

let scanned: Map<string, number[]> | null = null

function offendingFiles(): Map<string, number[]> {
  if (scanned) return scanned
  const found = new Map<string, number[]>()
  for (const dir of SCANNED)
    for (const file of sourceFiles(join(SRC, dir))) {
      const source = readFileSync(file, 'utf8')
      if (!source.includes('useMutation(')) continue
      const lines = silentMutations(source, file.endsWith('.tsx'))
      if (lines.length > 0) found.set(relative(SRC, file).split('\\').join('/'), lines)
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

describe('mutation-feedback: detector', () => {
  it('flags a mutation that says nothing on success', () => {
    expect(
      silentMutations(`const save = useMutation({ mutationFn: api.save, onSuccess: refresh })`),
    ).toEqual([1])
    expect(silentMutations(`const save = useMutation({ mutationFn: api.save })`)).toEqual([1])
  })

  it('accepts a declared success or a toast in onSuccess', () => {
    const source = `const a = useMutation({ mutationFn: f, meta: { success: 'Saved.' } })
const b = useMutation({ mutationFn: f, meta: { success: { inPlace: true } } })
const c = useMutation({ mutationFn: f, onSuccess: () => toast.success('Saved.') })
const d = useMutation({ mutationFn: f, onSuccess: () => { close(); flashToast('Done') } })`
    expect(silentMutations(source)).toEqual([])
  })

  it('does not count an error toast as success feedback', () => {
    const source = `const a = useMutation({ mutationFn: f, onSuccess: (r) => r.ok || toast.error('No') })
const b = useMutation({ mutationFn: f, onSuccess: () => toast('Failed', 'error') })`
    expect(silentMutations(source)).toEqual([1, 2])
  })

  it('flags options it cannot read', () => {
    expect(silentMutations(`const save = useMutation(options)`)).toEqual([1])
  })
})

describe('mutation-feedback: web/src routes and features', () => {
  it('every mutation declares its success feedback, or its file is exempted', () => {
    const listed = exemptions()
    const missing = [...offendingFiles()].flatMap(([file, lines]) =>
      file in listed && lines.length <= (listed[file]?.count ?? 0)
        ? []
        : [
            `${file}: useMutation at line ${lines.join(', ')} declares no success feedback. Add meta: { success: 'What happened.' } for a toast, meta: { success: { inPlace: true } } when the page visibly changes, or a toast in onSuccess — see docs/ux-principles/${PRINCIPLE}.md.`,
          ],
    )
    expect(missing).toEqual([])
  })

  it('no exemption outlives its need', () => {
    const offending = offendingFiles()
    const stale = Object.keys(exemptions()).flatMap((file) => {
      if (!existsSync(join(SRC, file)))
        return [`${file}: the file no longer exists — remove its exemption`]
      const left = offending.get(file)?.length ?? 0
      if (left === 0)
        return [`${file}: every mutation in it now declares its success — remove its exemption`]
      return left < (exemptions()[file]?.count ?? 0)
        ? [`${file}: only ${left} silent mutations left — lower its count to ${left}`]
        : []
    })
    expect(stale).toEqual([])
  })

  it('every exemption is debt with a count and gives a reason', () => {
    const bad = Object.entries(exemptions()).flatMap(([file, entry]) =>
      entry.kind === 'debt' && (entry.count ?? 0) > 0 && entry.reason.trim().length > 10
        ? []
        : [
            `${file}: needs kind "debt", a count above zero and a reason of more than ten characters`,
          ],
    )
    expect(bad).toEqual([])
  })

  it('only ever lowers the debt ceiling', () => {
    const debt = Object.values(exemptions()).reduce((sum, e) => sum + (e.count ?? 0), 0)
    expect(
      debt,
      'A new "debt" exemption is not allowed: declare the success feedback.',
    ).toBeLessThanOrEqual(DEBT_CEILING)
    expect(
      debt,
      `Debt fell to ${debt}: lower DEBT_CEILING in web/src/patterns/ux-mutation-feedback.test.ts to ${debt}.`,
    ).toBe(DEBT_CEILING)
  })
})
