import { existsSync, readFileSync, readdirSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'
import { describe, expect, it } from 'vitest'
import {
  SCANNED,
  PRINCIPLE,
  type Offender,
  listsWithoutSearch,
  MAY_RENDER_LIST,
  describeOffender,
} from './ux-detectors/list-quick-filter'

const SRC = join(__dirname, '..')

const EXEMPTIONS = join(SRC, '..', 'ux-exemptions.json')

const DEBT_CEILING = 15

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

let scanned: Map<string, Offender[]> | undefined

function offendingFiles(): Map<string, Offender[]> {
  if (scanned) return scanned
  const found = new Map<string, Offender[]>()
  for (const dir of SCANNED)
    for (const file of sourceFiles(join(SRC, dir))) {
      const source = readFileSync(file, 'utf8')
      if (!MAY_RENDER_LIST.test(source)) continue
      const offenders = listsWithoutSearch(source)
      if (offenders.length > 0) found.set(relative(SRC, file), offenders)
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

describe('list-quick-filter: detector', () => {
  const imports = "import { IndexPage, IndexSection } from '../../patterns'\n"

  it('does not accept a spread as search: search is passed explicitly', () => {
    const source = `${imports}const A = (p: P) => <IndexPage {...p} header={h} query={q} body={b} />`
    expect(listsWithoutSearch(source)).toEqual([{ tag: 'IndexPage', line: 2 }])
  })

  it('flags an IndexPage with a query and no search', () => {
    const source = `${imports}const A = () => <IndexPage header={h} query={q} body={b} />`
    expect(listsWithoutSearch(source)).toEqual([{ tag: 'IndexPage', line: 2 }])
  })

  it('flags an IndexSection with no search, one per element', () => {
    const source = `${imports}const A = () => <>
  <IndexSection title="a" query={q} body={b} />
  <IndexSection title="b" query={q} search={s} body={b} />
  <IndexSection title="c" query={q} body={b} />
</>`
    expect(listsWithoutSearch(source)).toEqual([
      { tag: 'IndexSection', line: 3 },
      { tag: 'IndexSection', line: 5 },
    ])
  })

  it('accepts a list that passes search, local or server', () => {
    const source = `${imports}const A = () => <>
  <IndexPage header={h} query={q} search={{ label: 'x', value: '', onChange, searchText }} body={b} />
  <IndexSection title="a" query={q} search={{ label: 'x', value: '', onChange, server: true }} body={b} />
</>`
    expect(listsWithoutSearch(source)).toEqual([])
  })

  it('counts a shared toolbar search only for named sections in the page sections', () => {
    const page = (toolbar: string, section: string, body = 'b') =>
      `${imports}const A = () => <IndexPage header={h} sharedToolbar={${toolbar}} body={${body}} sections={${section}} />`
    const named = '<IndexSection title="a" sectionId="a" query={q} body={b} />'
    const unnamed = '<IndexSection title="a" query={q} body={b} />'
    expect(listsWithoutSearch(page('{ search: s, sections: x }', named))).toEqual([])
    expect(listsWithoutSearch(page('{ sections: x }', named))).toEqual([
      { tag: 'IndexSection', line: 2 },
    ])
    expect(listsWithoutSearch(page('{ search: s, sections: x }', unnamed))).toEqual([
      { tag: 'IndexSection', line: 2 },
    ])
    expect(listsWithoutSearch(page('{ search: s, sections: x }', `<>${named}</>`, named))).toEqual([
      { tag: 'IndexSection', line: 2 },
    ])
  })

  it('treats an IndexPage with sections as a container', () => {
    const source = `${imports}const A = () => <IndexPage header={h} sections={<IndexSection title="a" query={q} search={s} body={b} />} />`
    expect(listsWithoutSearch(source)).toEqual([])
  })

  it('flags a generic element and an aliased import', () => {
    const source = `import { IndexPage as Listing } from '../../patterns'
const A = () => <Listing<Row> header={h} query={q} body={b} />`
    expect(listsWithoutSearch(source)).toEqual([{ tag: 'IndexPage', line: 2 }])
  })

  it('ignores a local component that happens to share the name', () => {
    const source = `function IndexSection() { return null }
const A = () => <IndexSection title="a" />`
    expect(listsWithoutSearch(source)).toEqual([])
  })

  it('flags a declared list that declares its search as debt', () => {
    const source = `import { ActivityList, CollapsibleList } from '../../patterns'
const A = () => <>
  <ActivityList label="Runs" items={i} search={{ debt: 'No search endpoint yet.' }} />
  <CollapsibleList items={i} search={{ bounded: 'Three fixed rows.' }} />
</>`
    expect(listsWithoutSearch(source)).toEqual([{ tag: 'ActivityList', line: 3, problem: 'debt' }])
  })

  it('flags browser filtering of a paginated list and accepts server search there', () => {
    const list = (search: string) => `import { LandingList } from '../../patterns/LandingPage'
const { fetchNextPage } = useRuns()
const A = () => <LandingList label="Runs" items={i} itemKey={k} search={${search}}>{r}</LandingList>`
    expect(listsWithoutSearch(list('{ text: (r) => r.title, noun }'))).toEqual([
      { tag: 'LandingList', line: 3, problem: 'paginated' },
    ])
    expect(listsWithoutSearch(list('{ onSearch: setTerm, noun }'))).toEqual([])
  })

  it('flags a declared list whose search is spread in', () => {
    const source = `import { CollapsibleList } from '../../patterns/CollapsibleList'
const A = (p: P) => <CollapsibleList {...p} />`
    expect(listsWithoutSearch(source)).toEqual([{ tag: 'CollapsibleList', line: 2 }])
  })

  it('ignores elements not imported from patterns', () => {
    const source = `import { IndexPage } from './somewhere'\nconst A = () => <IndexPage query={q} />`
    expect(listsWithoutSearch(source)).toEqual([])
  })
})

describe('list-quick-filter: web/src routes and features', () => {
  it('every list offers a search, or its file is exempted with a reason', () => {
    const listed = exemptions()
    const missing = [...offendingFiles()].flatMap(([file, offenders]) =>
      file in listed
        ? []
        : [
            `${file}: ${offenders.map((o) => `${describeOffender(o)} at line ${o.line}`).join(', ')}. Pass a search to it (searchText or server: true on IndexPage and IndexSection; text, onSearch, bounded or elsewhere on ActivityList, CollapsibleList and LandingList; onSearch when the list loads page by page) — see docs/ux-principles/${PRINCIPLE}.md. Only a collection bounded at 6 or fewer by construction may be added to web/ux-exemptions.json, as kind "bounded".`,
          ],
    )
    expect(missing).toEqual([])
  })

  it('no exemption outlives its need', () => {
    const offending = offendingFiles()
    const stale = Object.keys(exemptions()).flatMap((file) => {
      if (!existsSync(join(SRC, file)))
        return [`${file}: the file no longer exists — remove its exemption`]
      return offending.has(file)
        ? []
        : [`${file}: every list in it now has a search — remove its exemption`]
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
    const offending = offendingFiles()
    const debt = Object.entries(exemptions())
      .filter(([, e]) => e.kind === 'debt')
      .reduce(
        (sum, [file]) =>
          sum + Math.max(1, (offending.get(file) ?? []).filter((o) => o.problem === 'debt').length),
        0,
      )
    expect(
      debt,
      'A new "debt" declaration or exemption is not allowed: give the list a search.',
    ).toBeLessThanOrEqual(DEBT_CEILING)
    expect(
      debt,
      `Debt fell to ${debt}: lower DEBT_CEILING in web/src/patterns/ux-list-quick-filter.test.ts to ${debt}.`,
    ).toBe(DEBT_CEILING)
  })
})
