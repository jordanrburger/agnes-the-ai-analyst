import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'
import ts from 'typescript'
import { describe, expect, it } from 'vitest'

const SRC = join(__dirname, '..')
const OWN = join(__dirname, 'DropdownMenu.tsx')

function sourceFiles(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const full = join(dir, name)
    if (statSync(full).isDirectory()) return name === 'api' ? [] : sourceFiles(full)
    return /\.tsx?$/.test(name) && !/\.(test|stories)\.tsx?$/.test(name) ? [full] : []
  })
}

export function importsDesignDropdownMenu(source: string): boolean {
  const sf = ts.createSourceFile('x.tsx', source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX)
  return sf.statements.some((statement) => {
    if (!ts.isImportDeclaration(statement)) return false
    if (!ts.isStringLiteral(statement.moduleSpecifier)) return false
    if (statement.moduleSpecifier.text !== '@keboola/design') return false
    const named = statement.importClause?.namedBindings
    return (
      named !== undefined &&
      ts.isNamedImports(named) &&
      named.elements.some((el) => (el.propertyName ?? el.name).text === 'DropdownMenu')
    )
  })
}

const importers = sourceFiles(SRC)
  .filter((file) => file !== OWN && importsDesignDropdownMenu(readFileSync(file, 'utf8')))
  .map((file) => relative(SRC, file).split('\\').join('/'))

describe('DropdownMenu imports', () => {
  it('spots DropdownMenu imported from the design system', () => {
    expect(
      importsDesignDropdownMenu("import { Button, DropdownMenu } from '@keboola/design'"),
    ).toBe(true)
    expect(
      importsDesignDropdownMenu("import { DropdownMenu as Menu } from '@keboola/design'"),
    ).toBe(true)
    expect(importsDesignDropdownMenu("import { DropdownMenu } from './DropdownMenu'")).toBe(false)
  })

  it('come from the patterns, so every trigger opens a tap when the finger lifts', () => {
    expect(
      importers,
      "Import DropdownMenu from web/src/patterns/DropdownMenu: the design system's trigger opens on a touch press, which iPhone Safari closes again on release (.claude/rules/frontend-patterns.md).",
    ).toEqual([])
  })
})
