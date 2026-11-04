import { existsSync, readFileSync, readdirSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'
import ts from 'typescript'
import { describe, expect, it } from 'vitest'

const SRC = join(__dirname, '..')
const EXEMPTIONS = join(SRC, '..', 'ux-exemptions.json')
const SCANNED = ['routes', 'features']
const PRINCIPLE = 'loading-and-error-states'
const DEBT_CEILING = 188
const OWN_LOADERS = new Set(['Skeleton', 'DotsLoader', 'Spinner', 'Loader'])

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

export function looseStates(source: string): Finding[] {
  const sf = ts.createSourceFile('x.tsx', source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX)
  const found: Finding[] = []
  const visit = (node: ts.Node): void => {
    const head = ts.isJsxSelfClosingElement(node)
      ? node
      : ts.isJsxElement(node)
        ? node.openingElement
        : undefined
    if (head) {
      const tag = head.tagName.getText(sf)
      const line = sf.getLineAndCharacterOfPosition(node.getStart(sf)).line + 1
      if (OWN_LOADERS.has(tag)) found.push({ what: `its own <${tag}>`, line })
      if (tag === 'StateView') {
        const attrs = new Map(
          head.attributes.properties.flatMap((a) =>
            ts.isJsxAttribute(a) ? [[a.name.getText(sf), a] as const] : [],
          ),
        )
        const state = attrs.get('state')?.initializer
        if (state && ts.isStringLiteral(state) && state.text === 'failed' && !attrs.has('action'))
          found.push({ what: 'a failed StateView with no Try again', line })
      }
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
      const hits = looseStates(readFileSync(file, 'utf8'))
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

describe('loading-and-error-states: detector', () => {
  it('flags a page-made loader and a failed state with no retry', () => {
    const source = `const A = () => <>
  <Skeleton height={20} />
  <DotsLoader />
  <StateView state="failed" message="Could not load." />
</>`
    expect(looseStates(source).map((f) => f.line)).toEqual([2, 3, 4])
  })

  it('accepts the shared loading state and a failed state with an action', () => {
    const source = `const A = () => <>
  <StateView state="loading" message="Loading…" />
  <StateView state="failed" message="Could not load." action={<Retry />} />
  <PageSkeleton kind="detail" />
</>`
    expect(looseStates(source)).toEqual([])
  })
})

describe('loading-and-error-states: web/src routes and features', () => {
  it('loading and failed states come from the shared patterns, or the file is debt', () => {
    const listed = exemptions()
    const missing = [...offendingFiles()].flatMap(([file, hits]) =>
      hits.length <= (listed[file]?.count ?? 0)
        ? []
        : [
            `${file}: ${hits.map((h) => `${h.what} at line ${h.line}`).join(', ')}. Show loading with StateView state="loading" or the archetype's skeleton, and a failure with StateView state="failed" and a Try again action (archetypes add it when the query has refetch) — see docs/ux-principles/${PRINCIPLE}.md.`,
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
      `Debt fell to ${debt}: lower DEBT_CEILING in web/src/patterns/ux-loading-and-error-states.test.ts to ${debt}.`,
    ).toBe(DEBT_CEILING)
  })
})
