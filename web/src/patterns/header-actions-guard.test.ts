import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'
import ts from 'typescript'
import { describe, expect, it } from 'vitest'
import rawBaseline from './header-actions-baseline.json'

const baseline: { freeActions: string[]; handBuiltTitle: string[] } = rawBaseline

const SRC = join(__dirname, '..')
const ROOTS = [join(SRC, 'routes'), join(SRC, 'features')]

function sourceFiles(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const full = join(dir, name)
    if (statSync(full).isDirectory()) return sourceFiles(full)
    return name.endsWith('.tsx') && !/\.(test|stories)\.tsx$/.test(name) ? [full] : []
  })
}

// A header built in place or by an inline function (`header={(e) => ({ ...,
// actions })}`) carries an object literal with an `actions` key somewhere
// below the attribute; nested JSX is skipped so a child's own props don't count.
function hasActionsProperty(node: ts.Node, sf: ts.SourceFile): boolean {
  if (ts.isJsxElement(node) || ts.isJsxSelfClosingElement(node) || ts.isJsxFragment(node))
    return false
  if (
    ts.isObjectLiteralExpression(node) &&
    node.properties.some((q) => q.name?.getText(sf) === 'actions')
  )
    return true
  return ts.forEachChild(node, (child) => hasActionsProperty(child, sf) || undefined) ?? false
}

export function headerUses(source: string): { freeActions: boolean; handBuiltTitle: boolean } {
  const sf = ts.createSourceFile('x.tsx', source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX)
  const found = { freeActions: false, handBuiltTitle: false }
  const visit = (node: ts.Node): void => {
    // A helper typed as PageHeaderProps that builds a header with `actions`.
    if (
      (ts.isFunctionDeclaration(node) ||
        ts.isArrowFunction(node) ||
        ts.isFunctionExpression(node) ||
        ts.isVariableDeclaration(node)) &&
      node.type?.getText(sf).includes('PageHeaderProps') &&
      hasActionsProperty(node, sf)
    )
      found.freeActions = true
    if (ts.isJsxOpeningElement(node) || ts.isJsxSelfClosingElement(node)) {
      const tag = node.tagName.getText(sf)
      for (const p of node.attributes.properties) {
        if (!ts.isJsxAttribute(p)) continue
        const name = p.name.getText(sf)
        if (tag === 'PageHeader' && name === 'actions') found.freeActions = true
        const init = p.initializer
        const expr = init && ts.isJsxExpression(init) ? init.expression : undefined
        if (name === 'header' && expr && hasActionsProperty(expr, sf)) found.freeActions = true
        if (tag === 'h1' && name === 'className' && /\bpage-title\b/.test(init?.getText(sf) ?? ''))
          found.handBuiltTitle = true
      }
    }
    ts.forEachChild(node, visit)
  }
  visit(sf)
  return found
}

const usesByFile = ROOTS.flatMap(sourceFiles).map((file) => ({
  file: relative(SRC, file).split('\\').join('/'),
  ...headerUses(readFileSync(file, 'utf8')),
}))

const RULES =
  'A page header shows at most one secondaryAction, the primaryAction, then the ⋯ menu; several things to create become one "New" menu. See the Rules story at Patterns/ListToolbar.'

describe('page header guard', () => {
  it('spots free-form header actions and hand-built page titles, and nothing else', () => {
    expect(headerUses('const a = <PageHeader title="x" actions={<B />} />')).toEqual({
      freeActions: true,
      handBuiltTitle: false,
    })
    expect(headerUses('const a = <IndexPage header={{ title: "x", actions: <B /> }} />')).toEqual({
      freeActions: true,
      handBuiltTitle: false,
    })
    expect(headerUses('const a = <h1 className="page-title">x</h1>')).toEqual({
      freeActions: false,
      handBuiltTitle: true,
    })
    expect(
      headerUses('const a = <DetailPage header={(e) => ({ title: e.name, actions: <B /> })} />'),
    ).toEqual({ freeActions: true, handBuiltTitle: false })
    expect(
      headerUses('function h(): PageHeaderProps { return { title: "x", actions: <B /> } }'),
    ).toEqual({ freeActions: true, handBuiltTitle: false })
    expect(
      headerUses('const a = <IndexSection actions={<B />} header={{ title: "x" }} />'),
    ).toEqual({ freeActions: false, handBuiltTitle: false })
  })

  it('lets no new route or feature use the free-form header actions slot', () => {
    const added = usesByFile
      .filter((u) => u.freeActions && !baseline.freeActions.includes(u.file))
      .map((u) => u.file)
    expect(added, RULES).toEqual([])
  })

  it('lets no new route or feature hand-build a page title instead of PageHeader', () => {
    const added = usesByFile
      .filter((u) => u.handBuiltTitle && !baseline.handBuiltTitle.includes(u.file))
      .map((u) => u.file)
    expect(added, `Use PageHeader (title, count, help, subtitle). ${RULES}`).toEqual([])
  })

  it('only shrinks the baseline: a file that migrated leaves it', () => {
    const free = new Set(usesByFile.filter((u) => u.freeActions).map((u) => u.file))
    const title = new Set(usesByFile.filter((u) => u.handBuiltTitle).map((u) => u.file))
    const stale = [
      ...baseline.freeActions.filter((f) => !free.has(f)).map((f) => `freeActions: ${f}`),
      ...baseline.handBuiltTitle.filter((f) => !title.has(f)).map((f) => `handBuiltTitle: ${f}`),
    ]
    expect(stale, `Remove these from header-actions-baseline.json; it may only shrink.`).toEqual([])
  })
})
