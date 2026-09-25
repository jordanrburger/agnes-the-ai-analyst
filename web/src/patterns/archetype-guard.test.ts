import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'
import ts from 'typescript'
import { describe, expect, it } from 'vitest'
import { ARCHETYPES } from './IndexPage'
import bespoke from './bespoke.json'

const ROUTES = join(__dirname, '..', 'routes')

function routeFiles(dir = ROUTES): string[] {
  return readdirSync(dir).flatMap((name) => {
    const full = join(dir, name)
    if (statSync(full).isDirectory()) return routeFiles(full)
    return name.endsWith('.tsx') && name !== '__root.tsx' ? [full] : []
  })
}

/** Tag of the root element each `return` of the route's `component` function yields. */
export function rootTags(source: string): string[] {
  const sf = ts.createSourceFile(
    'route.tsx',
    source,
    ts.ScriptTarget.Latest,
    true,
    ts.ScriptKind.TSX,
  )
  let componentName: string | undefined
  const fns = new Map<string, ts.FunctionDeclaration>()
  const visit = (node: ts.Node): void => {
    if (ts.isFunctionDeclaration(node) && node.name) fns.set(node.name.text, node)
    if (
      ts.isPropertyAssignment(node) &&
      node.name.getText(sf) === 'component' &&
      ts.isIdentifier(node.initializer)
    )
      componentName = node.initializer.text
    ts.forEachChild(node, visit)
  }
  visit(sf)
  const fn = componentName ? fns.get(componentName) : undefined
  if (!fn?.body) return []
  const tags: string[] = []
  const collect = (node: ts.Node): void => {
    if (ts.isReturnStatement(node) && node.expression) {
      let e: ts.Expression = node.expression
      while (ts.isParenthesizedExpression(e)) e = e.expression
      if (ts.isJsxElement(e)) tags.push(e.openingElement.tagName.getText(sf))
      else if (ts.isJsxSelfClosingElement(e)) tags.push(e.tagName.getText(sf))
      else tags.push('<not jsx>')
    }
    if (!ts.isFunctionLike(node) || node === fn) ts.forEachChild(node, collect)
  }
  collect(fn)
  return tags
}

describe('archetype guard', () => {
  it('every route renders exactly one archetype at its root, or is allowlisted with a reason', () => {
    const offenders = routeFiles().flatMap((file) => {
      const rel = relative(ROUTES, file)
      if (rel in bespoke.routes) return []
      const tags = rootTags(readFileSync(file, 'utf8'))
      const ok = tags.length > 0 && tags.every((t) => (ARCHETYPES as readonly string[]).includes(t))
      return ok
        ? []
        : [
            `${rel}: root is ${tags.join(', ') || 'nothing'} — compose IndexPage/DetailPage/FormPage (see .claude/rules/frontend-patterns.md)`,
          ]
    })
    expect(offenders).toEqual([])
  })
  it('every bespoke entry names a file that exists and gives a reason', () => {
    for (const [rel, reason] of Object.entries(bespoke.routes)) {
      expect(statSync(join(ROUTES, rel)).isFile()).toBe(true)
      expect(String(reason).trim().length).toBeGreaterThan(10)
    }
  })
  it('rejects a route whose root is a hand-built element', () => {
    expect(
      rootTags(
        `const Route = createFileRoute('/x')({ component: X }); function X() { return <div/> }`,
      ),
    ).toEqual(['div'])
  })
})
