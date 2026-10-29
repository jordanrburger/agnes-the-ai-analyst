import { existsSync, readFileSync, readdirSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'
import ts from 'typescript'
import { describe, expect, it } from 'vitest'

const SRC = join(__dirname, '..')
const EXEMPTIONS = join(SRC, '..', 'ux-exemptions.json')
const SCANNED = ['routes', 'features']
const PRINCIPLE = 'list-quick-filter'
const DEBT_CEILING = 13

interface Exemption {
  kind: string
  reason: string
}

interface Offender {
  tag: string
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

function patternBindings(sf: ts.SourceFile): Map<string, string> {
  const bindings = new Map<string, string>()
  const declared = new Set<string>()
  const visit = (node: ts.Node): void => {
    if (
      ts.isImportDeclaration(node) &&
      ts.isStringLiteral(node.moduleSpecifier) &&
      /(^|\/)patterns(\/index|\/IndexPage|\/IndexSection)?$/.test(node.moduleSpecifier.text) &&
      node.importClause?.namedBindings &&
      ts.isNamedImports(node.importClause.namedBindings)
    )
      for (const el of node.importClause.namedBindings.elements) {
        const imported = (el.propertyName ?? el.name).text
        if (imported === 'IndexPage' || imported === 'IndexSection')
          bindings.set(el.name.text, imported)
      }
    if (
      (ts.isFunctionDeclaration(node) ||
        ts.isClassDeclaration(node) ||
        ts.isVariableDeclaration(node)) &&
      node.name &&
      ts.isIdentifier(node.name)
    )
      declared.add(node.name.text)
    ts.forEachChild(node, visit)
  }
  visit(sf)
  for (const name of declared) bindings.delete(name)
  return bindings
}

export function listsWithoutSearch(source: string): Offender[] {
  const sf = ts.createSourceFile(
    'file.tsx',
    source,
    ts.ScriptTarget.Latest,
    true,
    ts.ScriptKind.TSX,
  )
  const bindings = patternBindings(sf)
  const offenders: Offender[] = []
  const sharedSearch = (attr: ts.JsxAttributeLike | undefined): boolean => {
    const init = attr && ts.isJsxAttribute(attr) ? attr.initializer : undefined
    const expr = init && ts.isJsxExpression(init) ? init.expression : undefined
    return (
      !!expr &&
      ts.isObjectLiteralExpression(expr) &&
      expr.properties.some((p) => p.name?.getText(sf) === 'search')
    )
  }
  const visit = (node: ts.Node, covered: boolean): void => {
    const head = ts.isJsxElement(node)
      ? node.openingElement
      : ts.isJsxSelfClosingElement(node)
        ? node
        : undefined
    const kind = head && bindings.get(head.tagName.getText(sf))
    if (!head || !kind) {
      ts.forEachChild(node, (child) => visit(child, covered))
      return
    }
    const attrs = new Map(
      head.attributes.properties.flatMap((a) =>
        ts.isJsxAttribute(a) ? [[a.name.getText(sf), a] as const] : [],
      ),
    )
    const container = kind === 'IndexPage' && attrs.has('sections')
    const filteredByShared = covered && attrs.has('sectionId')
    if (!container && !filteredByShared && !attrs.has('search'))
      offenders.push({
        tag: kind,
        line: sf.getLineAndCharacterOfPosition(head.getStart(sf)).line + 1,
      })
    const sharedSections =
      container && sharedSearch(attrs.get('sharedToolbar')) ? attrs.get('sections') : undefined
    for (const attr of head.attributes.properties) visit(attr, attr === sharedSections)
    if (ts.isJsxElement(node)) for (const child of node.children) visit(child, false)
  }
  visit(sf, false)
  return offenders
}

const MAY_RENDER_LIST = /\bIndex(?:Page|Section)\b/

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
            `${file}: ${offenders.map((o) => `${o.tag} at line ${o.line}`).join(', ')} has no search. Pass a search to it (searchText, or server: true when its query searches the whole collection) — see docs/ux-principles/${PRINCIPLE}.md. Only a collection bounded at 6 or fewer by construction may be added to web/ux-exemptions.json, as kind "bounded".`,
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
    const debt = Object.values(exemptions()).filter((e) => e.kind === 'debt').length
    expect(
      debt,
      'A new "debt" exemption is not allowed: give the list a search.',
    ).toBeLessThanOrEqual(DEBT_CEILING)
    expect(
      debt,
      `Debt fell to ${debt}: lower DEBT_CEILING in web/src/patterns/ux-list-quick-filter.test.ts to ${debt}.`,
    ).toBe(DEBT_CEILING)
  })
})
