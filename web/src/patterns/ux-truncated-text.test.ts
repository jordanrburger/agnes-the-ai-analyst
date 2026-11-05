import { existsSync, readFileSync, readdirSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'
import ts from 'typescript'
import { describe, expect, it } from 'vitest'

const SRC = join(__dirname, '..')
const EXEMPTIONS = join(SRC, '..', 'ux-exemptions.json')
const SCANNED = ['routes', 'features']
const PRINCIPLE = 'truncated-text-can-be-read'
const DEBT_CEILING = 8
const TRUNCATES = /(^|[\s"'`])tw:(truncate|line-clamp-\d)(?=[\s"'`]|$)/

interface Exemption {
  kind: string
  reason: string
  count?: number
}

interface Finding {
  what: string
  line: number
}

function sourceFiles(dir: string): string[] {
  if (!existsSync(dir)) return []
  return readdirSync(dir).flatMap((name) => {
    const full = join(dir, name)
    if (statSync(full).isDirectory()) return sourceFiles(full)
    return name.endsWith('.tsx') && !/\.(test|stories)\.tsx$/.test(name) ? [full] : []
  })
}

export function unreadableTruncations(source: string): Finding[] {
  const sf = ts.createSourceFile('x.tsx', source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX)
  const found: Finding[] = []
  const visit = (node: ts.Node): void => {
    const head = ts.isJsxSelfClosingElement(node)
      ? node
      : ts.isJsxElement(node)
        ? node.openingElement
        : undefined
    if (head && /^([a-z]|AppLink$)/.test(head.tagName.getText(sf))) {
      const attrs = new Map(
        head.attributes.properties.flatMap((a) =>
          ts.isJsxAttribute(a) ? [[a.name.getText(sf), a] as const] : [],
        ),
      )
      const className = attrs.get('className')?.initializer?.getText(sf) ?? ''
      if (TRUNCATES.test(className) && !attrs.has('title') && !attrs.has('aria-label'))
        found.push({
          what: `<${head.tagName.getText(sf)}> cut with an ellipsis and no title`,
          line: sf.getLineAndCharacterOfPosition(node.getStart(sf)).line + 1,
        })
    }
    ts.forEachChild(node, visit)
  }
  visit(sf)
  return found
}

let scanned: Map<string, Finding[]> | null = null

function offendingFiles(): Map<string, Finding[]> {
  if (scanned) return scanned
  const found = new Map<string, Finding[]>()
  for (const dir of SCANNED)
    for (const file of sourceFiles(join(SRC, dir))) {
      const source = readFileSync(file, 'utf8')
      if (!/tw:(truncate|line-clamp)/.test(source)) continue
      const hits = unreadableTruncations(source)
      if (hits.length > 0) found.set(relative(SRC, file).split('\\').join('/'), hits)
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

describe('truncated-text-can-be-read: detector', () => {
  it('flags truncated text with no title', () => {
    const source = `const A = () => <>
  <span className="tw:truncate">{name}</span>
  <p className="tw:line-clamp-2 tw:text-sm">{text}</p>
  <AppLink href={h} className="tw:truncate">{name}</AppLink>
</>`
    expect(unreadableTruncations(source).map((f) => f.line)).toEqual([2, 3, 4])
  })

  it('accepts a title, an aria-label or a component', () => {
    const source = `const A = () => <>
  <span className="tw:truncate" title={name}>{name}</span>
  <span className="tw:truncate" aria-label={name}>{name}</span>
  <Truncated text={name} />
</>`
    expect(unreadableTruncations(source)).toEqual([])
  })
})

describe('truncated-text-can-be-read: web/src routes and features', () => {
  it('truncated text can be read in full, or the file is debt', () => {
    const listed = exemptions()
    const missing = [...offendingFiles()].flatMap(([file, hits]) =>
      hits.length <= (listed[file]?.count ?? 0)
        ? []
        : [
            `${file}: ${hits.map((h) => `${h.what} at line ${h.line}`).join(', ')}. Give the element title={fullText} (or use Truncated from @keboola/design), so the cut text can be read on hover — see docs/ux-principles/${PRINCIPLE}.md.`,
          ],
    )
    expect(missing).toEqual([])
  })

  it('no exemption outlives its need', () => {
    const offending = offendingFiles()
    const stale = Object.entries(exemptions()).flatMap(([file, entry]) => {
      const left = offending.get(file)?.length ?? 0
      if (left === 0) return [`${file}: nothing left to exempt — remove its exemption`]
      return left < (entry.count ?? 0)
        ? [`${file}: only ${left} left — lower its count to ${left}`]
        : []
    })
    expect(stale).toEqual([])
  })

  it('every exemption is debt with a count and a reason', () => {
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
    expect(debt).toBeLessThanOrEqual(DEBT_CEILING)
    expect(
      debt,
      `Debt fell to ${debt}: lower DEBT_CEILING in web/src/patterns/ux-truncated-text.test.ts to ${debt}.`,
    ).toBe(DEBT_CEILING)
  })
})
