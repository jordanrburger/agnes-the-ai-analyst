import { existsSync, readFileSync, readdirSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'
import { describe, expect, it } from 'vitest'
import {
  SCANNED,
  PRINCIPLE,
  type Finding,
  searchInComponentState,
} from './ux-detectors/list-state-in-url'

const SRC = join(__dirname, '..')

const EXEMPTIONS = join(SRC, '..', 'ux-exemptions.json')

const NOT_DEBT = new Set(['not-a-page', 'url-backed'])

const DEBT_CEILING = 65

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
      if (!source.includes('useState')) continue
      const hits = searchInComponentState(source)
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

describe('list-state-in-url: detector', () => {
  it('flags a list search whose term lives in useState', () => {
    const source = `function Page() {
  const [term, setTerm] = useState('')
  return <IndexPage search={{ label: 'Search', value: term, onChange: setTerm }} />
}
const body = { search: { value: term, onChange: (v) => setQ(v) } }
function Other() { const [q, setQ] = useState('') }`
    expect(searchInComponentState(source).map((f) => f.line)).toEqual([3])
  })

  it('counts the same setter name in two components as two searches', () => {
    const source = `function A() {
  const [term, setTerm] = useState('')
  return <ListSearch count={1} noun={n} value={term} onChange={setTerm} />
}
function B() {
  const [term, setTerm] = useState('')
  return <ListSearch count={1} noun={n} value={term} onChange={setTerm} />
}`
    expect(searchInComponentState(source).map((f) => f.line)).toEqual([3, 7])
  })

  it('ignores a parameter that only shares the name of a state setter', () => {
    const source = `function Page() {
  const [term, setTerm] = useState('')
  return <ListSearch count={1} noun={n} value={term} onChange={setTerm} />
}
function Section({ setTerm }: { setTerm: (v: string) => void }) {
  return <ListSearch count={1} noun={n} value={q} onChange={setTerm} />
}`
    expect(searchInComponentState(source).map((f) => f.line)).toEqual([3])
  })

  it('flags a search control or a search setter handed to another component', () => {
    const source = `function Page() {
  const [term, setTerm] = useState('')
  const [skillTerm, setSkillTerm] = useState('')
  const [open, setOpen] = useState(false)
  return <>
    <ListSearch count={1} noun={n} value={term} onChange={setTerm} />
    {sections({ skillTerm, setSkillTerm, setOpen })}
  </>
}`
    expect(searchInComponentState(source).map((f) => f.line)).toEqual([6, 7])
  })

  it('accepts a search written to the URL', () => {
    const source = `function Page() {
  const search = Route.useSearch()
  return <IndexPage search={{ label: 'Search', value: search.q ?? '', onChange: (q) => navigate({ search: { q } }) }} />
}`
    expect(searchInComponentState(source)).toEqual([])
  })
})

describe('list-state-in-url: web/src routes and features', () => {
  it('a list search lives in the URL, or the file is debt', () => {
    const listed = exemptions()
    const missing = [...offendingFiles()].flatMap(([file, hits]) =>
      NOT_DEBT.has(listed[file]?.kind ?? '') || hits.length <= (listed[file]?.count ?? 0)
        ? []
        : [
            `${file}: ${hits.map((h) => `${h.what} at line ${h.line}`).join(', ')}. Keep the term in the route's search params (validateSearch + navigate with replace), so reload, Back and a copied link return to the same list — see docs/ux-principles/${PRINCIPLE}.md.`,
          ],
    )
    expect(missing).toEqual([])
  })

  it('no exemption outlives its need', () => {
    const offending = offendingFiles()
    const stale = Object.entries(exemptions()).flatMap(([file, entry]) => {
      const left = offending.get(file)?.length ?? 0
      if (left === 0) return [`${file}: nothing left to exempt — remove its exemption`]
      if (NOT_DEBT.has(entry.kind)) return []
      return left < (entry.count ?? 0)
        ? [`${file}: only ${left} left — lower its count to ${left}`]
        : []
    })
    expect(stale).toEqual([])
  })

  it('every exemption is debt with a count and a reason', () => {
    const bad = Object.entries(exemptions()).flatMap(([file, entry]) =>
      ((entry.kind === 'debt' && (entry.count ?? 0) > 0) || NOT_DEBT.has(entry.kind)) &&
      entry.reason.trim().length > 10
        ? []
        : [
            `${file}: needs kind "debt" with a count above zero, or "not-a-page" / "url-backed", and a reason of more than ten characters`,
          ],
    )
    expect(bad).toEqual([])
  })

  it('only ever lowers the debt ceiling', () => {
    const debt = Object.values(exemptions())
      .filter((e) => e.kind === 'debt')
      .reduce((sum, e) => sum + (e.count ?? 0), 0)
    expect(debt).toBeLessThanOrEqual(DEBT_CEILING)
    expect(
      debt,
      `Debt fell to ${debt}: lower DEBT_CEILING in web/src/patterns/ux-list-state-in-url.test.ts to ${debt}.`,
    ).toBe(DEBT_CEILING)
  })
})
