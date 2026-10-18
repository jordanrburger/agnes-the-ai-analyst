import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'
import ts from 'typescript'
import { describe, expect, it } from 'vitest'
import baseline from './sharing-vocabulary-baseline.json'

const SRC = join(__dirname, '..')
const ROOTS = [join(SRC, 'routes'), join(SRC, 'features')]
const RETIRED = new Set([
  'Only you',
  'Selected people',
  'Everyone signed in',
  'Anyone with the link',
  'Specific groups',
  'Owner only',
  'Shared with a group',
  'Share pending',
  'Waiting for an admin to approve',
])

function sourceFiles(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const full = join(dir, name)
    if (statSync(full).isDirectory()) return sourceFiles(full)
    return /\.tsx?$/.test(name) && !/\.(test|stories)\.tsx?$/.test(name) ? [full] : []
  })
}

export function retiredSharingWords(source: string): string[] {
  const sf = ts.createSourceFile('x.tsx', source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX)
  const found: string[] = []
  const visit = (node: ts.Node) => {
    const text =
      ts.isStringLiteral(node) || ts.isNoSubstitutionTemplateLiteral(node)
        ? node.text
        : ts.isJsxText(node)
          ? node.text
          : undefined
    if (text !== undefined && RETIRED.has(text.trim())) found.push(text.trim())
    ts.forEachChild(node, visit)
  }
  visit(sf)
  return found
}

const offenders = ROOTS.flatMap(sourceFiles)
  .filter((file) => retiredSharingWords(readFileSync(file, 'utf8')).length > 0)
  .map((file) => relative(SRC, file).split('\\').join('/'))

const RULES =
  'Sharing words come from web/src/patterns/sharing.ts (SHARING_LABEL, SHARING_PENDING, sharingLabel, sharingTooltip), see D46 in .claude/rules/frontend-decisions.md.'

describe('sharing vocabulary', () => {
  it('spots a retired label written as a string or as JSX text', () => {
    expect(retiredSharingWords("const a = 'Only you'")).toEqual(['Only you'])
    expect(retiredSharingWords('const a = <b>Selected people</b>')).toEqual(['Selected people'])
    expect(retiredSharingWords("const a = 'Only you can see this'")).toEqual([])
    expect(retiredSharingWords("const a = 'Waiting for an admin to approve'")).toEqual([
      'Waiting for an admin to approve',
    ])
  })

  it('lets no new feature or route hard-code a retired sharing label', () => {
    const added = offenders.filter((f) => !baseline.files.includes(f))
    expect(added, `Use the shared vocabulary. ${RULES}`).toEqual([])
  })

  it('only shrinks the baseline: a file that migrated leaves it', () => {
    const stale = baseline.files.filter((f) => !offenders.includes(f))
    expect(stale, `Remove these from sharing-vocabulary-baseline.json. ${RULES}`).toEqual([])
  })
})
