import { existsSync, readFileSync, readdirSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'
import ts from 'typescript'
import { describe, expect, it } from 'vitest'
import { FINISHED_WORD, NEEDS_OWNER_WORD, SIGN_IN_WORDS, STATUS_WORDS } from './statusWords'

const SRC = join(__dirname, '..')
const EXEMPTIONS = join(SRC, '..', 'ux-exemptions.json')
const SCANNED = ['routes', 'features']
const PRINCIPLE = 'one-meaning-one-word-one-mark'
const DEBT_CEILING = 0

const WORDS = new Set(
  [
    ...Object.values(STATUS_WORDS),
    ...Object.values(SIGN_IN_WORDS),
    NEEDS_OWNER_WORD,
    FINISHED_WORD,
    'Queued',
  ].map((word) => word.toLowerCase()),
)

interface Exemption {
  kind: string
  reason: string
}

interface Finding {
  word: string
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

function literalText(node: ts.Node): string | null {
  if (ts.isJsxText(node)) return node.text.trim() || null
  if (ts.isJsxExpression(node) && node.expression && ts.isStringLiteralLike(node.expression))
    return node.expression.text.trim()
  return null
}

export function statusBadges(source: string): Finding[] {
  const sf = ts.createSourceFile('x.tsx', source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX)
  const found: Finding[] = []
  const visit = (node: ts.Node): void => {
    if (ts.isJsxElement(node) && node.openingElement.tagName.getText(sf) === 'Badge') {
      const text = node.children
        .map(literalText)
        .filter((t): t is string => t !== null)
        .join(' ')
      if (WORDS.has(text.toLowerCase()))
        found.push({
          word: text,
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
      if (!source.includes('<Badge')) continue
      const hits = statusBadges(source)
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

describe('status-badge: detector', () => {
  it('flags a Badge whose label is a status word', () => {
    expect(statusBadges(`const A = () => <Badge color="red-inverse">Failed</Badge>`)).toEqual([
      { word: 'Failed', line: 1 },
    ])
    expect(statusBadges(`const A = () => <Badge>{'Paused'}</Badge>`)).toEqual([
      { word: 'Paused', line: 1 },
    ])
  })

  it('accepts a Badge that names a category', () => {
    expect(
      statusBadges(`const A = () => <><Badge>Built in</Badge><Badge>{kind}</Badge></>`),
    ).toEqual([])
  })
})

describe('status-badge: web/src routes and features', () => {
  it('a state from the shared vocabulary is a StatusMark, not a Badge', () => {
    const listed = exemptions()
    const missing = [...offendingFiles()].flatMap(([file, hits]) =>
      file in listed
        ? []
        : [
            `${file}: ${hits.map((h) => `Badge "${h.word}" at line ${h.line}`).join(', ')} shows a state as a category. Use StatusMark with its tone (statusWords.ts) — see docs/ux-principles/${PRINCIPLE}.md and D32/D61.`,
          ],
    )
    expect(missing).toEqual([])
  })

  it('no exemption outlives its need', () => {
    const offending = offendingFiles()
    const stale = Object.keys(exemptions()).flatMap((file) =>
      offending.has(file)
        ? []
        : [`${file}: it shows no state as a Badge now — remove its exemption`],
    )
    expect(stale).toEqual([])
  })

  it('only ever lowers the debt ceiling', () => {
    const debt = Object.values(exemptions()).filter((e) => e.kind === 'debt').length
    expect(debt).toBeLessThanOrEqual(DEBT_CEILING)
    expect(
      debt,
      `Debt fell to ${debt}: lower DEBT_CEILING in web/src/patterns/status-badge-guard.test.ts to ${debt}.`,
    ).toBe(DEBT_CEILING)
  })
})
