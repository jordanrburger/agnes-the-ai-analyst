import { existsSync, readFileSync, readdirSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'
import ts from 'typescript'
import { describe, expect, it } from 'vitest'

const SRC = join(__dirname, '..')
const EXEMPTIONS = join(SRC, '..', 'ux-exemptions.json')
const SCANNED = ['routes', 'features']
const PRINCIPLE = 'errors-are-readable'
const DEBT_CEILING = 0
const SURFACES = new Set(['Note', 'StateView', 'Alert', 'FormGroup.Error'])
const ERROR_PROPS = new Set(['error', 'errorMessage'])
const ERROR_NAMES = /^(e|err|error|reason|cause)$/

interface Exemption {
  kind: string
  reason: string
}

function sourceFiles(dir: string): string[] {
  if (!existsSync(dir)) return []
  return readdirSync(dir).flatMap((name) => {
    const full = join(dir, name)
    if (statSync(full).isDirectory()) return sourceFiles(full)
    return name.endsWith('.tsx') && !/\.(test|stories)\.tsx$/.test(name) ? [full] : []
  })
}

function rawMessage(node: ts.Node): boolean {
  if (!ts.isPropertyAccessExpression(node) || node.name.text !== 'message') return false
  const target = node.expression
  if (ts.isIdentifier(target)) return ERROR_NAMES.test(target.text)
  return ts.isPropertyAccessExpression(target) && target.name.text === 'error'
}

export function rawErrorTexts(source: string): number[] {
  const sf = ts.createSourceFile('x.tsx', source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX)
  const lines: number[] = []
  const visit = (node: ts.Node, shown: boolean): void => {
    let inside = shown
    if (ts.isJsxElement(node) && SURFACES.has(node.openingElement.tagName.getText(sf)))
      inside = true
    if (ts.isJsxSelfClosingElement(node) && SURFACES.has(node.tagName.getText(sf))) inside = true
    if (ts.isJsxAttribute(node)) {
      const name = node.name.getText(sf)
      if (name === 'details') return
      if (ERROR_PROPS.has(name)) inside = true
    }
    if (inside && rawMessage(node))
      lines.push(sf.getLineAndCharacterOfPosition(node.getStart(sf)).line + 1)
    ts.forEachChild(node, (child) => visit(child, inside))
  }
  visit(sf, false)
  return lines
}

let scanned: Map<string, number[]> | null = null

function offendingFiles(): Map<string, number[]> {
  if (scanned) return scanned
  const found = new Map<string, number[]>()
  for (const dir of SCANNED)
    for (const file of sourceFiles(join(SRC, dir))) {
      const source = readFileSync(file, 'utf8')
      if (!source.includes('.message')) continue
      const lines = rawErrorTexts(source)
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

describe('errors-are-readable: detector', () => {
  it('flags a raw error message shown in a surface or an error prop', () => {
    const source = `const A = () => <>
  <Note tone="danger">Could not load: {query.error.message}</Note>
  <StateView state="failed" message={\`Failed: \${error.message}\`} />
  <FormGroup.Error>{e.message}</FormGroup.Error>
  <DialogShell error={save.error?.message} />
</>`
    expect(rawErrorTexts(source)).toEqual([2, 3, 4, 5])
  })

  it('accepts humanError, technical details and other messages', () => {
    const source = `const A = () => <>
  <Note tone="danger">{humanError(query.error)}</Note>
  <Note details={{ summary: 'Technical details', body: query.error.message }} />
  <Note>{failure.message}</Note>
  <span>{error.message}</span>
</>`
    expect(rawErrorTexts(source)).toEqual([])
  })
})

describe('errors-are-readable: web/src routes and features', () => {
  it('an error shown to a person goes through humanError, or the file is debt', () => {
    const listed = exemptions()
    const missing = [...offendingFiles()].flatMap(([file, lines]) =>
      listed[file]
        ? []
        : [
            `${file}: raw error text at line ${lines.join(', ')}. Show humanError(error) from web/src/api/errorMessages instead — see docs/ux-principles/${PRINCIPLE}.md.`,
          ],
    )
    expect(missing).toEqual([])
  })

  it('no exemption outlives its need', () => {
    const offending = offendingFiles()
    const stale = Object.keys(exemptions()).flatMap((file) =>
      offending.has(file) ? [] : [`${file}: nothing left to exempt — remove its exemption`],
    )
    expect(stale).toEqual([])
  })

  it('only ever lowers the debt ceiling', () => {
    const debt = Object.values(exemptions()).filter((e) => e.kind === 'debt').length
    expect(debt).toBeLessThanOrEqual(DEBT_CEILING)
  })
})
