import { existsSync, readFileSync, readdirSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'
import { describe, expect, it } from 'vitest'
import { SCANNED, PRINCIPLE, loudCells } from './ux-detectors/exceptions-carry-marks'

const SRC = join(__dirname, '..')

const EXEMPTIONS = join(SRC, '..', 'ux-exemptions.json')

const KINDS = ['debt', 'status-board']

const DEBT_CEILING = 16

interface Exemption {
  kind: string
  reason: string
}

function sourceFiles(dir: string): string[] {
  if (!existsSync(dir)) return []
  return readdirSync(dir).flatMap((name) => {
    const full = join(dir, name)
    if (statSync(full).isDirectory()) return sourceFiles(full)
    return name.endsWith('.tsx') && !/\.(test|stories)\.tsx$/.test(name) ? [full] : []
  })
}

let scanned: Map<string, number[]> | null = null

function offendingFiles(): Map<string, number[]> {
  if (scanned) return scanned
  const found = new Map<string, number[]>()
  for (const dir of SCANNED)
    for (const file of sourceFiles(join(SRC, dir))) {
      const source = readFileSync(file, 'utf8')
      if (!source.includes('<StatusMark')) continue
      const lines = loudCells(source)
      if (lines.length > 0) found.set(relative(SRC, file).split('\\').join('/'), lines)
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

describe('exceptions-carry-marks: detector', () => {
  it('flags a table cell that can mark a settled row', () => {
    const source = `const columns = [
  { id: 'state', cell: (r) => <StatusMark tone={toneOf(r)} /> },
  { id: 'ok', cell: () => <StatusMark tone="ready" /> },
]`
    expect(loudCells(source)).toEqual([2, 3])
  })

  it('accepts quiet, bare, an exception-only tone or a mark outside a cell', () => {
    const source = `const columns = [
  { id: 'a', cell: (r) => <StatusMark tone={toneOf(r)} quiet /> },
  { id: 'b', cell: (r) => r.failed && <StatusMark tone="failed" /> },
  { id: 'c', cell: (r) => <StatusMark tone={toneOf(r)} bare /> },
]
const Header = () => <StatusMark tone={tone} />`
    expect(loudCells(source)).toEqual([])
  })
})

describe('exceptions-carry-marks: web/src routes and features', () => {
  it('a list marks only the rows that need attention, or its file is exempted', () => {
    const listed = exemptions()
    const missing = [...offendingFiles()].flatMap(([file, lines]) =>
      file in listed
        ? []
        : [
            `${file}: StatusMark in a table cell at line ${lines.join(', ')} can mark a settled row. Pass quiet so ready, stopped and hasn't-run rows stay blank — see docs/ux-principles/${PRINCIPLE}.md. A column whose job is to compare every row's state goes in web/ux-exemptions.json as "status-board".`,
          ],
    )
    expect(missing).toEqual([])
  })

  it('no exemption outlives its need', () => {
    const offending = offendingFiles()
    const stale = Object.keys(exemptions()).flatMap((file) =>
      offending.has(file) ? [] : [`${file}: its list is quiet now — remove its exemption`],
    )
    expect(stale).toEqual([])
  })

  it(`every exemption is ${KINDS.join(' or ')} and gives a reason`, () => {
    const bad = Object.entries(exemptions()).flatMap(([file, entry]) =>
      KINDS.includes(entry.kind) && entry.reason.trim().length > 10
        ? []
        : [`${file}: needs kind ${KINDS.join(' | ')} and a reason of more than ten characters`],
    )
    expect(bad).toEqual([])
  })

  it('only ever lowers the debt ceiling', () => {
    const debt = Object.values(exemptions()).filter((e) => e.kind === 'debt').length
    expect(debt).toBeLessThanOrEqual(DEBT_CEILING)
    expect(
      debt,
      `Debt fell to ${debt}: lower DEBT_CEILING in web/src/patterns/ux-exceptions-carry-marks.test.ts to ${debt}.`,
    ).toBe(DEBT_CEILING)
  })
})
