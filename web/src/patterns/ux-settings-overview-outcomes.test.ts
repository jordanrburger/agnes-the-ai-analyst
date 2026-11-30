import { existsSync, readFileSync, readdirSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'
import { describe, expect, it } from 'vitest'
import {
  SCANNED,
  PRINCIPLE,
  MAY_COLLAPSE,
  type Finding,
  collapsedWithoutSummary,
  findings,
} from './ux-detectors/settings-overview-outcomes'

const SRC = join(__dirname, '..')

const EXEMPTIONS = join(SRC, '..', 'ux-exemptions.json')

const DEBT_CEILING = 3

const KINDS = new Set(['debt', 'not-settings'])

interface SectionExemption {
  kind: string
  reason: string
}

interface Exemption {
  count: number
  sections: Record<string, SectionExemption>
}

function sourceFiles(dir: string): string[] {
  if (!existsSync(dir)) return []
  return readdirSync(dir).flatMap((name) => {
    const full = join(dir, name)
    if (statSync(full).isDirectory()) return sourceFiles(full)
    return name.endsWith('.tsx') && !/\.(test|stories)\.tsx$/.test(name) ? [full] : []
  })
}

let scanned: Map<string, Finding[]> | null = null

function offendingFiles(): Map<string, Finding[]> {
  if (scanned) return scanned
  const found = new Map<string, Finding[]>()
  for (const dir of SCANNED)
    for (const file of sourceFiles(join(SRC, dir))) {
      const source = readFileSync(file, 'utf8')
      if (!MAY_COLLAPSE.test(source)) continue
      const hits = collapsedWithoutSummary(source)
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

const sectionsOf = (hits: Finding[]) => hits.map((h) => h.section)

describe('settings-overview-outcomes: detector', () => {
  it('flags a section that starts collapsed with no summary or a fixed one', () => {
    const source = `const s = [
  { id: 'a', title: 'A', collapsible: 'closed', body: b },
  { id: 'b', title: 'B', meta: 'What this section is for', collapsible: 'closed', body: b },
  { id: 'c', title: 'C', meta: \`Fixed\`, collapsible: 'closed' as const, body: b },
  { id: 'd', title: 'D', meta: <>Fixed</>, collapsible: 'closed', body: b },
]`
    expect(collapsedWithoutSummary(source)).toEqual([
      { section: 'a', what: 'section "a" starts collapsed with no meta summary', line: 2 },
      {
        section: 'b',
        what: 'section "b" starts collapsed with fixed text as its meta summary',
        line: 3,
      },
      {
        section: 'c',
        what: 'section "c" starts collapsed with fixed text as its meta summary',
        line: 4,
      },
      {
        section: 'd',
        what: 'section "d" starts collapsed with fixed text as its meta summary',
        line: 5,
      },
    ])
  })

  it('accepts a summary computed from the saved value, a fallback included', () => {
    const source = `const s = [
  { id: 'a', meta: pluralize(n, 'token'), collapsible: 'closed', body: b },
  { id: 'b', meta: summary?.files ?? 'Uploads the app can read', collapsible: 'closed', body: b },
  { id: 'c', meta: <>{count} rules</>, collapsible: 'closed', body: b },
  { id: 'd', meta: on ? 'On' : 'Off', collapsible: 'closed', body: b },
  { id: 'e', meta: <Timestamp value={savedAt} />, collapsible: 'closed', body: b },
  { id: 'f', meta: <span title={name}>Owner</span>, collapsible: 'closed', body: b },
]`
    expect(collapsedWithoutSummary(source)).toEqual([])
  })

  it('flags a summary that is empty, or empty in one state, and fixed text nested in JSX', () => {
    const source = `const s = [
  { id: 'a', meta: undefined, collapsible: 'closed', body: b },
  { id: 'b', meta: watching ? 'Watching' : undefined, collapsible: 'closed', body: b },
  { id: 'c', meta: on && 'On', collapsible: 'closed', body: b },
  { id: 'd', meta: <span><strong>Fixed</strong> text</span>, collapsible: 'closed', body: b },
]`
    expect(collapsedWithoutSummary(source).map((f) => f.what)).toEqual([
      'section "a" starts collapsed with no meta summary',
      'section "b" starts collapsed with a meta summary that is empty in one state',
      'section "c" starts collapsed with a meta summary that is empty in one state',
      'section "d" starts collapsed with fixed text as its meta summary',
    ])
  })

  it('counts a section that starts collapsed only in some states', () => {
    const source = `const s = { id: 'a', collapsible: ready ? ('open' as const) : ('closed' as const), body: b }`
    expect(sectionsOf(collapsedWithoutSummary(source))).toEqual(['a'])
  })

  it('ignores a section that starts open or does not fold', () => {
    const source = `const s = [
  { id: 'a', collapsible: 'open', body: b },
  { id: 'b', body: b },
]`
    expect(collapsedWithoutSummary(source)).toEqual([])
  })

  it('leaves activity, history and usage sections alone', () => {
    const source = `const s = [
  { id: 'activity', collapsible: 'closed', body: b },
  { id: 'usage', meta: 'How often it is opened', collapsible: 'closed', body: b },
  { id: 'logs', collapsible: 'closed', body: b },
  { id: 'deployments', collapsible: 'closed', body: b },
]`
    expect(collapsedWithoutSummary(source)).toEqual([])
  })

  it('leaves a section rebuilt from a spread to the definition it copies', () => {
    const source = `const s = sections.map((section) => ({ ...section, collapsible: 'closed' as const }))`
    expect(collapsedWithoutSummary(source)).toEqual([])
  })

  it('flags a SectionCard element and names it by its id or title', () => {
    const source = `const A = () => <>
  <SectionCard id="x" title="X" collapsible="closed" meta="Fixed">a</SectionCard>
  <SectionCard id={\`origins-\${id}\`} title="Y" collapsible="closed">b</SectionCard>
  <SectionCard title="Z" collapsible={open ? 'open' : 'closed'} meta={summary}>c</SectionCard>
</>`
    expect(sectionsOf(collapsedWithoutSummary(source))).toEqual(['x', 'origins-*'])
  })

  it('reports each finding with its line for the post-edit hook', () => {
    const source = `const s = { id: 'a', collapsible: 'closed', body: b }`
    expect(findings(source, 'features/a.tsx')).toEqual([
      { line: 1, what: 'section "a" starts collapsed with no meta summary' },
    ])
  })
})

describe('settings-overview-outcomes: web/src routes and features', () => {
  it('every collapsed section has a saved-value summary, or is exempted with a reason', () => {
    const listed = exemptions()
    const missing = [...offendingFiles()].flatMap(([file, hits]) =>
      hits
        .filter((hit) => !(hit.section in (listed[file]?.sections ?? {})))
        .map(
          (hit) =>
            `${file}:${hit.line}: ${hit.what}. Give it a meta that states what is saved in it (the value or state, never what the section is for) — see docs/ux-principles/${PRINCIPLE}.md. A section that holds no saved value (instructions, a related-record list, a computed readout) may be added to web/ux-exemptions.json as kind "not-settings" with a reason.`,
        ),
    )
    expect(missing).toEqual([])
  })

  it('no exemption outlives its need', () => {
    const offending = offendingFiles()
    const stale = Object.entries(exemptions()).flatMap(([file, entry]) => {
      if (!existsSync(join(SRC, file)))
        return [`${file}: the file no longer exists — remove its exemption`]
      const hits = offending.get(file) ?? []
      const found = new Set(sectionsOf(hits))
      const gone = Object.keys(entry.sections)
        .filter((section) => !found.has(section))
        .map((section) => `${file}: section "${section}" now passes — remove its exemption`)
      const count =
        hits.length === entry.count
          ? []
          : [`${file}: ${hits.length} sections found — set its count to ${hits.length}`]
      return [...gone, ...count]
    })
    expect(stale).toEqual([])
  })

  it('every exempted section is debt or not-settings and gives a reason', () => {
    const bad = Object.entries(exemptions()).flatMap(([file, entry]) =>
      Object.entries(entry.sections).flatMap(([section, e]) =>
        KINDS.has(e.kind) && e.reason.trim().length > 10
          ? []
          : [
              `${file} "${section}": needs kind "debt" or "not-settings" and a reason of more than ten characters`,
            ],
      ),
    )
    expect(bad).toEqual([])
  })

  it('only ever lowers the debt ceiling', () => {
    const debt = Object.values(exemptions()).reduce(
      (sum, entry) => sum + Object.values(entry.sections).filter((e) => e.kind === 'debt').length,
      0,
    )
    expect(
      debt,
      'A new "debt" exemption is not allowed: give the section a summary of its saved value.',
    ).toBeLessThanOrEqual(DEBT_CEILING)
    expect(
      debt,
      `Debt fell to ${debt}: lower DEBT_CEILING in web/src/patterns/ux-settings-overview-outcomes.test.ts to ${debt}.`,
    ).toBe(DEBT_CEILING)
  })
})
