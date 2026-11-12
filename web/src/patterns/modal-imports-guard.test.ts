import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'
import ts from 'typescript'
import { describe, expect, it } from 'vitest'
import baseline from './modal-imports-baseline.json'

const SRC = join(__dirname, '..')
const ROOTS = [join(SRC, 'routes'), join(SRC, 'features')]
const CHROME = new Set(['Modal', 'Sheet', 'AlertModal', 'FullScreenModal'])

function sourceFiles(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const full = join(dir, name)
    if (statSync(full).isDirectory()) return sourceFiles(full)
    return /\.tsx?$/.test(name) && !/\.(test|stories)\.tsx?$/.test(name) ? [full] : []
  })
}

export function importsDialogChrome(source: string): boolean {
  const sf = ts.createSourceFile('x.tsx', source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX)
  return sf.statements.some((statement) => {
    if (!ts.isImportDeclaration(statement)) return false
    if (!ts.isStringLiteral(statement.moduleSpecifier)) return false
    if (statement.moduleSpecifier.text !== '@keboola/design') return false
    const named = statement.importClause?.namedBindings
    return (
      named !== undefined &&
      ts.isNamedImports(named) &&
      named.elements.some((el) => CHROME.has((el.propertyName ?? el.name).text))
    )
  })
}

const importers = ROOTS.flatMap(sourceFiles)
  .filter((file) => importsDialogChrome(readFileSync(file, 'utf8')))
  .map((file) => relative(SRC, file).split('\\').join('/'))

const RULES =
  'Dialogs and side panels come from web/src/patterns (DialogShell, ConfirmAction, ResultDialog, SidePanel), see D31 in .claude/rules/frontend-decisions.md.'

describe('dialog chrome imports', () => {
  it('spots Modal, Sheet, AlertModal and FullScreenModal imported from the design system', () => {
    expect(importsDialogChrome("import { Button, Modal } from '@keboola/design'")).toBe(true)
    expect(importsDialogChrome("import { Sheet as Panel } from '@keboola/design'")).toBe(true)
    expect(importsDialogChrome("import { Button } from '@keboola/design'")).toBe(false)
    expect(importsDialogChrome("import { Modal } from './local'")).toBe(false)
  })

  it('lets no new feature or route build its own dialog chrome', () => {
    const added = importers.filter((f) => !baseline.files.includes(f))
    expect(added, `Use the shared dialog patterns. ${RULES}`).toEqual([])
  })

  it('only shrinks the baseline: a file that migrated leaves it', () => {
    const stale = baseline.files.filter((f) => !importers.includes(f))
    expect(stale, `Remove these from modal-imports-baseline.json. ${RULES}`).toEqual([])
  })
})
