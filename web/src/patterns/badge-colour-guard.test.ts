import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'
import ts from 'typescript'
import { describe, expect, it } from 'vitest'
import rawBaseline from './badge-colour-baseline.json'

const baseline: { files: string[] } = rawBaseline

const SRC = join(__dirname, '..')

const SOLID = new Set([
  'red',
  'amber',
  'green',
  'blue',
  'purple',
  'orange',
  'cyan',
  'teal',
  'gray',
  'gray-darker',
  'green-darker',
  'sidebar-primary',
])

function sourceFiles(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const full = join(dir, name)
    if (statSync(full).isDirectory()) return sourceFiles(full)
    return name.endsWith('.tsx') && !/\.(test|stories)\.tsx$/.test(name) ? [full] : []
  })
}

export function solidBadgeColours(source: string): string[] {
  const sf = ts.createSourceFile('x.tsx', source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX)
  const found: string[] = []
  const literals = (node: ts.Node) => {
    if (ts.isStringLiteral(node) && SOLID.has(node.text)) found.push(node.text)
    node.forEachChild(literals)
  }
  const visit = (node: ts.Node) => {
    if (
      (ts.isJsxSelfClosingElement(node) || ts.isJsxOpeningElement(node)) &&
      node.tagName.getText(sf) === 'Badge'
    ) {
      for (const prop of node.attributes.properties) {
        if (ts.isJsxAttribute(prop) && prop.name.getText(sf) === 'color' && prop.initializer) {
          literals(prop.initializer)
        }
      }
    }
    node.forEachChild(visit)
  }
  visit(sf)
  return found
}

const offenders = sourceFiles(SRC)
  .filter((file) => solidBadgeColours(readFileSync(file, 'utf8')).length > 0)
  .map((file) => relative(SRC, file).split('\\').join('/'))

const RULES =
  'A Badge names a kind or a category in a soft colour (the -inverse colours). A status is a StatusMark, never a Badge. See D32 and D58.'

describe('soft badges only: badge colour guard', () => {
  it('spots a solid colour on a Badge, and nothing else', () => {
    expect(solidBadgeColours(`<Badge color="red">Breaking</Badge>`)).toEqual(['red'])
    expect(solidBadgeColours(`<Badge color={x ? 'green' : 'gray-inverse'}>a</Badge>`)).toEqual([
      'green',
    ])
    expect(solidBadgeColours(`<Badge color="orange-inverse">Breaking</Badge>`)).toEqual([])
    expect(solidBadgeColours(`<Tag color="red">x</Tag>`)).toEqual([])
  })

  it('adds no new file with a solid Badge colour', () => {
    const added = offenders.filter((file) => !baseline.files.includes(file))
    expect(added, RULES).toEqual([])
  })

  it('drops a file from the baseline once it no longer uses a solid colour', () => {
    const fixed = baseline.files.filter((file) => !offenders.includes(file))
    expect(fixed, 'Remove these from badge-colour-baseline.json').toEqual([])
  })
})
