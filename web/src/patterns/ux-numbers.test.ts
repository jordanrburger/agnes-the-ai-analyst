import { existsSync, readFileSync, readdirSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'
import ts from 'typescript'
import { describe, expect, it } from 'vitest'

const SRC = join(__dirname, '..')
const EXEMPTIONS = join(SRC, '..', 'ux-exemptions.json')
const SCANNED = ['routes', 'features', 'chrome', 'api']
const PRINCIPLE = 'numbers'
const DEBT_CEILING = 1
const RAW_METHODS = new Set(['toFixed', 'toLocaleString'])

interface Exemption {
  kind: string
  reason: string
}

function sourceFiles(dir: string): string[] {
  if (!existsSync(dir)) return []
  return readdirSync(dir).flatMap((name) => {
    const full = join(dir, name)
    if (statSync(full).isDirectory()) return sourceFiles(full)
    return /\.tsx?$/.test(name) && !/\.(test|stories)\.tsx?$/.test(name) && !name.endsWith('.d.ts')
      ? [full]
      : []
  })
}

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

let scanned: Map<string, number[]> | undefined

function offendingFiles(): Map<string, number[]> {
  if (scanned) return scanned
  const found = new Map<string, number[]>()
  for (const dir of SCANNED)
    for (const file of sourceFiles(join(SRC, dir))) {
      const source = readFileSync(file, 'utf8')
      if (!/toFixed|toLocaleString|NumberFormat/.test(source)) continue
      const lines = rawNumberFormats(source)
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

describe('numbers: detector', () => {
  it('flags toFixed, toLocaleString and a page-made Intl.NumberFormat', () => {
    const source = `const a = \`\${(share * 100).toFixed(1)}%\`
const b = rows.toLocaleString('en-US')
const c = new Intl.NumberFormat('en', { style: 'currency', currency: 'EUR' })`
    expect(rawNumberFormats(source)).toEqual([1, 2, 3])
  })

  it('accepts the shared helpers', () => {
    const source = `const a = formatPercent(share, { digits: 1 })
const b = formatNumber(rows)
const c = formatBytes(size)`
    expect(rawNumberFormats(source)).toEqual([])
  })
})

describe('numbers: web/src routes, features, chrome and api', () => {
  it('every number, size and percent goes through numberFormat, or its file is exempted with a reason', () => {
    const listed = exemptions()
    const missing = [...offendingFiles()].flatMap(([file, lines]) =>
      file in listed
        ? []
        : [
            `${file}: line ${lines.join(', ')} formats a number by hand. Use formatNumber, formatBytes, formatPercent or formatUsd from web/src/patterns/numberFormat (a date goes through web/src/patterns/timeFormat) — see docs/ux-principles/${PRINCIPLE}.md.`,
          ],
    )
    expect(missing).toEqual([])
  })

  it('no exemption outlives its need', () => {
    const offending = offendingFiles()
    const stale = Object.keys(exemptions()).flatMap((file) => {
      if (!existsSync(join(SRC, file)))
        return [`${file}: the file no longer exists — remove its exemption`]
      return offending.has(file) ? [] : [`${file}: it now uses numberFormat — remove its exemption`]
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
    expect(debt, 'A new "debt" exemption is not allowed: use numberFormat.').toBeLessThanOrEqual(
      DEBT_CEILING,
    )
    expect(
      debt,
      `Debt fell to ${debt}: lower DEBT_CEILING in web/src/patterns/ux-numbers.test.ts to ${debt}.`,
    ).toBe(DEBT_CEILING)
  })
})
