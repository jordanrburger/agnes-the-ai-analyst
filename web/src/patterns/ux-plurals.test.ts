import { existsSync, readFileSync, readdirSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'
import ts from 'typescript'
import { describe, expect, it } from 'vitest'

const SRC = join(__dirname, '..')
const EXEMPTIONS = join(SRC, '..', 'ux-exemptions.json')
const PRINCIPLE = 'plurals'
const DEBT_CEILING = 0
const WORD_NAME = /^(one|many|other|singular|plural|noun|word)s?$/i
const COMPARISON = new Set([
  ts.SyntaxKind.EqualsEqualsEqualsToken,
  ts.SyntaxKind.EqualsEqualsToken,
  ts.SyntaxKind.ExclamationEqualsEqualsToken,
  ts.SyntaxKind.ExclamationEqualsToken,
])

const NEGATED = new Set([
  ts.SyntaxKind.ExclamationEqualsEqualsToken,
  ts.SyntaxKind.ExclamationEqualsToken,
])

interface Exemption {
  kind: string
  reason: string
}

function sourceFiles(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const full = join(dir, name)
    if (statSync(full).isDirectory()) return sourceFiles(full)
    return /\.tsx?$/.test(name) && !/\.(test|stories)\.tsx?$/.test(name) && !name.endsWith('.d.ts')
      ? [full]
      : []
  })
}

function unwrap(expr: ts.Expression): ts.Expression {
  return ts.isParenthesizedExpression(expr) ? unwrap(expr.expression) : expr
}

function isOne(expr: ts.Expression): boolean {
  const e = unwrap(expr)
  return ts.isNumericLiteral(e) && e.text === '1'
}

const COUNTED_ONE = /(^|[^\w.])1 [A-Za-z]/
const NUMBER_WORDS = new Set([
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

function pluralPair(a: string, b: string): boolean {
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

function pluralVariants(one: string, other: string): boolean {
  if (one === other) return false
  const words = (s: string) => s.split(/\s+/).map((w) => w.replace(/[.,:;!?]+$/, ''))
  const [a, b] = [words(one), words(other)]
  return a.length === b.length && a.every((w, i) => pluralPair(w, b[i] ?? ''))
}

function wordName(e: ts.Expression): boolean {
  if (ts.isIdentifier(e)) return WORD_NAME.test(e.text)
  if (ts.isPropertyAccessExpression(e)) return WORD_NAME.test(e.name.text)
  return false
}

function literalText(e: ts.Expression): string | null {
  if (ts.isStringLiteralLike(e)) return e.text
  if (ts.isTemplateExpression(e))
    return [e.head.text, ...e.templateSpans.map((s) => s.literal.text)].join(' ')
  return null
}

function pickedWords(one: ts.Expression, other: ts.Expression): boolean {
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

let scanned: Map<string, number[]> | undefined

function offendingFiles(): Map<string, number[]> {
  if (scanned) return scanned
  const found = new Map<string, number[]>()
  for (const file of sourceFiles(SRC)) {
    const source = readFileSync(file, 'utf8')
    if (!/[!=]=/.test(source)) continue
    const lines = manualPlurals(source)
    if (lines.length > 0) found.set(relative(SRC, file), lines)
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

describe('plurals: detector', () => {
  it('flags a word picked by comparing a count with one', () => {
    const source = `const a = \`\${n} \${n === 1 ? 'table' : 'tables'}\`
const b = \`item\${count !== 1 ? 's' : ''}\` + (n === 1 ? 'it was' : 'they were')
const c = n === 1 ? '1 hour' : \`\${n} hours\`
const d = (n: number, one: string, many: string) => (n === 1 ? one : many)
const e = rows.length === 1 ? noun.one : noun.other
const f = n === 1 ? \`1 tool isn't available\` : \`\${n} tools aren't available\`
const g = n === 1 ? '1 item' : '2 items'`
    expect(manualPlurals(source)).toEqual([1, 2, 2, 3, 4, 5, 6, 7])
  })

  it('ignores a comparison with one that picks something other than words, or a singular sentence of its own', () => {
    const source = `const a = parts.length === 1 ? parts[0] : parts.join(', ')
const b = calls === 1 ? TABLES : []
const c = pluralize(n, 'table')
const d = n === 1 ? \`Archived “\${title}”\` : \`Archived \${n} conversations\`
const f = step === 1 ? 'make-slide__page is-on' : 'make-slide__page'
const g = step === 1 ? '2 changes since v1' : '1 change since v2'
const e = days === 1 ? 'yesterday' : \`\${days} days ago\``
    expect(manualPlurals(source)).toEqual([])
  })
})

describe('plurals: web/src', () => {
  it('every count and word goes through pluralize, or its file is exempted with a reason', () => {
    const listed = exemptions()
    const missing = [...offendingFiles()].flatMap(([file, lines]) =>
      file in listed
        ? []
        : [
            `${file}: line ${lines.join(', ')} picks a word by comparing a count with 1. Use pluralize(count, one, other?) or pluralWord(count, one, other?) from web/src/patterns/pluralize — see docs/ux-principles/${PRINCIPLE}.md.`,
          ],
    )
    expect(missing).toEqual([])
  })

  it('no exemption outlives its need', () => {
    const offending = offendingFiles()
    const stale = Object.keys(exemptions()).flatMap((file) => {
      if (!existsSync(join(SRC, file)))
        return [`${file}: the file no longer exists — remove its exemption`]
      return offending.has(file) ? [] : [`${file}: it now uses pluralize — remove its exemption`]
    })
    expect(stale).toEqual([])
  })

  it('every exemption is bounded or debt and gives a reason', () => {
    const bad = Object.entries(exemptions()).flatMap(([file, entry]) =>
      (entry.kind === 'bounded' || entry.kind === 'debt') && entry.reason.trim().length > 10
        ? []
        : [`${file}: needs kind "bounded" or "debt" and a reason of more than ten characters`],
    )
    expect(bad).toEqual([])
  })

  it('only ever lowers the debt ceiling', () => {
    const debt = Object.values(exemptions()).filter((e) => e.kind === 'debt').length
    expect(debt, 'A new "debt" exemption is not allowed: use pluralize.').toBeLessThanOrEqual(
      DEBT_CEILING,
    )
    expect(
      debt,
      `Debt fell to ${debt}: lower DEBT_CEILING in web/src/patterns/ux-plurals.test.ts to ${debt}.`,
    ).toBe(DEBT_CEILING)
  })
})
