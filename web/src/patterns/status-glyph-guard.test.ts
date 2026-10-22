import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'
import ts from 'typescript'
import { describe, expect, it } from 'vitest'
import rawBaseline from './status-glyph-baseline.json'

const baseline: { files: string[] } = rawBaseline

const SRC = join(__dirname, '..')
const PATTERNS = __dirname

const STATUS_GLYPHS = new Set([
  'TriangleAlert',
  'OctagonAlert',
  'CircleAlert',
  'MessageCircleQuestion',
  'LoaderCircle',
  'CircleStop',
  'CircleCheck',
  'AlertTriangle',
  'AlertOctagon',
  'AlertCircle',
  'CheckCircle',
  'CheckCircle2',
  'CircleCheckBig',
  'StopCircle',
  'Loader2',
])

function sourceFiles(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const full = join(dir, name)
    if (statSync(full).isDirectory()) return full === PATTERNS ? [] : sourceFiles(full)
    return /\.tsx?$/.test(name) && !/\.(test|stories)\.tsx?$/.test(name) ? [full] : []
  })
}

export function statusGlyphImports(source: string): string[] {
  const sf = ts.createSourceFile('x.tsx', source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX)
  const found: string[] = []
  sf.forEachChild((node) => {
    if (!ts.isImportDeclaration(node)) return
    if (!ts.isStringLiteral(node.moduleSpecifier)) return
    if (node.moduleSpecifier.text !== '@keboola/design/icons') return
    const named = node.importClause?.namedBindings
    if (!named || !ts.isNamedImports(named)) return
    for (const el of named.elements) {
      const name = (el.propertyName ?? el.name).text
      if (STATUS_GLYPHS.has(name.replace(/Icon$/, ''))) found.push(name)
    }
  })
  return found
}

const offenders = sourceFiles(SRC)
  .filter((file) => statusGlyphImports(readFileSync(file, 'utf8')).length > 0)
  .map((file) => relative(SRC, file).split('\\').join('/'))

const RULES =
  'A status is drawn by StatusMark from statusWords.ts: one meaning, one word, one mark, one colour. See the Rules story at Patterns/StatusMark.'

describe('one-meaning-one-word-one-mark: status glyph guard', () => {
  it('spots a status glyph imported from the design system icons, and nothing else', () => {
    expect(
      statusGlyphImports(`import { TriangleAlertIcon, XIcon } from '@keboola/design/icons'`),
    ).toEqual(['TriangleAlertIcon'])
    expect(
      statusGlyphImports(
        `import { CircleCheck, AlertTriangle, Loader2Icon, CircleX } from '@keboola/design/icons'`,
      ),
    ).toEqual(['CircleCheck', 'AlertTriangle', 'Loader2Icon'])
    expect(statusGlyphImports(`import { XIcon } from '@keboola/design/icons'`)).toEqual([])
    expect(statusGlyphImports(`import { TriangleAlertIcon } from 'lucide-react'`)).toEqual([])
  })

  it('lets no file outside the patterns import a status glyph', () => {
    const added = offenders.filter((f) => !baseline.files.includes(f))
    expect(added, RULES).toEqual([])
  })

  it('only shrinks the baseline: a file that migrated leaves it', () => {
    const stale = baseline.files.filter((f) => !offenders.includes(f))
    expect(stale, 'Remove these from status-glyph-baseline.json; it may only shrink.').toEqual([])
  })
})
