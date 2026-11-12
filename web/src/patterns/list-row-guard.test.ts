import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'
import ts from 'typescript'
import { describe, expect, it } from 'vitest'
import rawBaseline from './list-row-baseline.json'

const baseline: { files: string[] } = rawBaseline

const SRC = join(__dirname, '..')
const ROOTS = [join(SRC, 'features'), join(SRC, 'routes')]

function sourceFiles(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const full = join(dir, name)
    if (statSync(full).isDirectory()) return sourceFiles(full)
    return name.endsWith('.tsx') && !/\.(test|stories)\.tsx$/.test(name) ? [full] : []
  })
}

const ROW_BUTTON = /<Button\b(?:[^>]|=>)*?\bclassName=(?:"[^"]*|'[^']*|\{[^}]*)(?:^|[^a-z])row/

export function buttonRows(source: string): boolean {
  return ROW_BUTTON.test(source)
}

const ROW_CLASS = /(?:^|[\s"'`])(?:[\w-]+-)?row(?=[\s"'`]|$)/
const NATIVE_CONTROLS = new Set(['a', 'button', 'input', 'select', 'textarea', 'label', 'form'])

export function handBuiltRows(source: string): string[] {
  const sf = ts.createSourceFile('x.tsx', source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX)
  const found: string[] = []
  const visit = (node: ts.Node): void => {
    const head = ts.isJsxSelfClosingElement(node)
      ? node
      : ts.isJsxElement(node)
        ? node.openingElement
        : undefined
    if (head) {
      const tag = head.tagName.getText(sf)
      const attrs = new Map(
        head.attributes.properties.flatMap((a) =>
          ts.isJsxAttribute(a) ? [[a.name.getText(sf), a] as const] : [],
        ),
      )
      const role = attrs.get('role')?.initializer
      const roleText = role && ts.isStringLiteral(role) ? role.text : null
      const className = attrs.get('className')?.initializer?.getText(sf) ?? ''
      if (
        /^[a-z]/.test(tag) &&
        !NATIVE_CONTROLS.has(tag) &&
        ((attrs.has('onClick') && roleText === null) || roleText === 'button')
      )
        found.push(`clickable <${tag}>`)
      if ((tag === 'a' || tag === 'AppLink') && ROW_CLASS.test(className))
        found.push(`hand-styled row <${tag}>`)
    }
    ts.forEachChild(node, visit)
  }
  visit(sf)
  return found
}

const offenders = ROOTS.flatMap(sourceFiles)
  .filter((file) => {
    const source = readFileSync(file, 'utf8')
    return buttonRows(source) || handBuiltRows(source).length > 0
  })
  .map((file) => relative(SRC, file).split('\\').join('/'))

const RULES =
  'A clickable row is ListRow (or IndexBody onRowActivate, a TitleCell link, an IndexCardLink), never a Button with row content, a clickable div or a hand-styled row anchor. See the Rules story at Patterns/ListRow.'

describe('a-clickable-row-is-a-row: list row guard', () => {
  it('spots a Button whose className names a row, and nothing else', () => {
    expect(buttonRows(`<Button variant="invisible" className="run-index__row" />`)).toBe(true)
    expect(buttonRows(`<Button\n  className="agent-row run"\n/>`)).toBe(true)
    expect(buttonRows(`<Button className="toolbar-action" />`)).toBe(false)
    expect(buttonRows(`<ListRow className="row" />`)).toBe(false)
  })

  it('spots a clickable div, a role=button element and a hand-styled row anchor', () => {
    expect(handBuiltRows(`<div className="x" onClick={open}>{name}</div>`)).toEqual([
      'clickable <div>',
    ])
    expect(handBuiltRows(`<li role="button" tabIndex={0}>{name}</li>`)).toEqual(['clickable <li>'])
    expect(handBuiltRows(`<AppLink href={href} className="agents-row">{name}</AppLink>`)).toEqual([
      'hand-styled row <AppLink>',
    ])
  })

  it('leaves controls, listbox options and non-row links alone', () => {
    const source = `<>
  <button onClick={go}>Go</button>
  <li role="option" onClick={pick}>{name}</li>
  <AppLink href={href} className="adp-row__name">{name}</AppLink>
  <ListRow onClick={open} />
</>`
    expect(handBuiltRows(source)).toEqual([])
  })

  it('lets no feature or route add a Button row', () => {
    const added = offenders.filter((f) => !baseline.files.includes(f))
    expect(added, RULES).toEqual([])
  })

  it('only shrinks the baseline: a file that migrated leaves it', () => {
    const stale = baseline.files.filter((f) => !offenders.includes(f))
    expect(stale, 'Remove these from list-row-baseline.json; it may only shrink.').toEqual([])
  })
})
