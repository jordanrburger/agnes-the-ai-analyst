import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'
import ts from 'typescript'
import { describe, expect, it } from 'vitest'

const ROUTES = join(__dirname, '..', 'routes')

const LEGACY: Record<string, string> = {
  'admin/mcp-sources_.$source_id.tsx':
    'React twin not live yet; its header moves to the slots when the page is cut over',
  'admin/store/submissions/$submission_id.tsx':
    'React twin not live yet; Delete moves into the menu when the page is cut over',
  'wallet/allowances/$user_id.tsx': 'Reuses the wallet list header; gets its own header next',
  'wallet/purchases/$purchase_id.tsx': 'Reuses the wallet list header; gets its own header next',
  'wallet/mandates/$mandate_id.tsx': 'Reuses the wallet list header; gets its own header next',
  'wallet/merchants/$merchant_id.tsx': 'Reuses the wallet list header; gets its own header next',
}

function routeFiles(dir = ROUTES): string[] {
  return readdirSync(dir).flatMap((name) => {
    const full = join(dir, name)
    if (statSync(full).isDirectory()) return routeFiles(full)
    return name.endsWith('.tsx') && !name.endsWith('.test.tsx') ? [full] : []
  })
}

export function legacyHeaderKeys(source: string): string[] {
  const sf = ts.createSourceFile(
    'route.tsx',
    source,
    ts.ScriptTarget.Latest,
    true,
    ts.ScriptKind.TSX,
  )
  const found = new Set<string>()
  const inspect = (node: ts.Node): void => {
    if (ts.isObjectLiteralExpression(node)) {
      for (const prop of node.properties) {
        const name = prop.name && ts.isIdentifier(prop.name) ? prop.name.text : undefined
        if (name === 'actions' || name === 'badges') found.add(name)
        if (ts.isSpreadAssignment(prop) && !ts.isCallExpression(prop.expression))
          found.add(`...${prop.expression.getText(sf)}`)
      }
      return
    }
    ts.forEachChild(node, inspect)
  }
  const visit = (node: ts.Node): void => {
    if (
      ts.isJsxAttribute(node) &&
      node.name.getText(sf) === 'header' &&
      ts.isJsxOpeningLikeElement(node.parent.parent) &&
      node.parent.parent.tagName.getText(sf).startsWith('DetailPage')
    ) {
      if (node.initializer) inspect(node.initializer)
      return
    }
    ts.forEachChild(node, visit)
  }
  visit(sf)
  return [...found].sort()
}

describe('DetailPage header slots', () => {
  it('flags free-form actions, extra badges and spread-in headers', () => {
    expect(
      legacyHeaderKeys(
        '<DetailPage header={(r) => ({ eyebrow: "X", title: r.n, actions: <b />, badges: <i />, ...shell.header })} />',
      ),
    ).toEqual(['...shell.header', 'actions', 'badges'])
    expect(
      legacyHeaderKeys(
        '<DetailPage header={(r) => ({ eyebrow: "X", title: r.n, status: s, ...headerActions(r) })} />',
      ),
    ).toEqual([])
  })

  it('detail pages use the status, action and menu slots', () => {
    const offenders = routeFiles()
      .map(
        (file) => [relative(ROUTES, file), legacyHeaderKeys(readFileSync(file, 'utf8'))] as const,
      )
      .filter(([rel, keys]) => keys.length > 0 && !(rel in LEGACY))
      .map(([rel, keys]) => `${rel}: ${keys.join(', ')}`)
    expect(
      offenders,
      'A DetailPage header takes `status`, `secondaryAction`, `primaryAction` and `menu` (destructive items marked `danger`), never free-form `actions` or `badges`.',
    ).toEqual([])
  })

  it('the legacy list only shrinks', () => {
    expect(Object.keys(LEGACY).length).toBeLessThanOrEqual(6)
    const stale = Object.keys(LEGACY).filter((rel) => {
      const file = join(ROUTES, rel)
      try {
        return legacyHeaderKeys(readFileSync(file, 'utf8')).length === 0
      } catch {
        return true
      }
    })
    expect(stale, 'Remove these from LEGACY: they no longer use the legacy header.').toEqual([])
  })
})
