import { existsSync, readFileSync, readdirSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'
import { describe, expect, it } from 'vitest'
import {
  SCANNED,
  PRINCIPLE,
  type Offender,
  localDateFormatting,
  MAY_FORMAT_DATES,
} from './ux-detectors/dates'

const SRC = join(__dirname, '..')

const EXEMPTIONS = join(SRC, '..', 'ux-exemptions.json')

const DEBT_CEILING = 0

interface Exemption {
  kind: string
  reason: string
}

function sourceFiles(dir: string): string[] {
  if (!existsSync(dir)) return []
  return readdirSync(dir).flatMap((name) => {
    const full = join(dir, name)
    if (statSync(full).isDirectory()) return sourceFiles(full)
    return /\.tsx?$/.test(name) && !/\.(test|stories)\.tsx?$/.test(name) && !name.endsWith('.d.ts')
      ? [full]
      : []
  })
}

let scanned: Map<string, Offender[]> | undefined

function offendingFiles(): Map<string, Offender[]> {
  if (scanned) return scanned
  const found = new Map<string, Offender[]>()
  for (const dir of SCANNED)
    for (const file of sourceFiles(join(SRC, dir))) {
      const source = readFileSync(file, 'utf8')
      if (!MAY_FORMAT_DATES.test(source)) continue
      const offenders = localDateFormatting(source)
      if (offenders.length > 0) found.set(relative(SRC, file), offenders)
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

describe('dates: detector', () => {
  it('flags date-only locale methods and Intl date formatters', () => {
    const source = `const a = d.toLocaleDateString('en')
const b = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium' })
const c = new Intl.RelativeTimeFormat('en')`
    expect(localDateFormatting(source).map((o) => o.what)).toEqual([
      'toLocaleDateString',
      'Intl.DateTimeFormat',
      'Intl.RelativeTimeFormat',
    ])
  })

  it('flags toLocaleString on a date but not on a number', () => {
    const source = `const a = new Date(x).toLocaleString()
const b = createdAt.toLocaleString()
const c = n.toLocaleString(undefined, { hour: '2-digit' })
const d = count.toLocaleString()
const e = total.toLocaleString('en', { maximumFractionDigits: 2 })`
    expect(localDateFormatting(source).map((o) => o.line)).toEqual([1, 2, 3])
  })

  it('flags a local relative-time or date helper', () => {
    const source = `function relativeTime(iso: string) { return iso }
const timeAgo = (iso: string) => iso
const formatDateTime = function (v: string) { return v }
const formatBytes = (n: number) => String(n)`
    expect(localDateFormatting(source).map((o) => o.what)).toEqual([
      'helper relativeTime',
      'helper timeAgo',
      'helper formatDateTime',
    ])
  })
})

describe('dates: web/src routes and features', () => {
  it('every point in time goes through the Timestamp pattern, or its file is exempted', () => {
    const listed = exemptions()
    const missing = [...offendingFiles()].flatMap(([file, offenders]) =>
      file in listed
        ? []
        : [
            `${file}: ${offenders.map((o) => `${o.what} at line ${o.line}`).join(', ')}. Render a point in time with <Timestamp> or formatTimestamp from the patterns barrel — see docs/ux-principles/${PRINCIPLE}.md.`,
          ],
    )
    expect(missing).toEqual([])
  })

  it('no exemption outlives its need', () => {
    const offending = offendingFiles()
    const stale = Object.keys(exemptions()).flatMap((file) => {
      if (!existsSync(join(SRC, file)))
        return [`${file}: the file no longer exists — remove its exemption`]
      return offending.has(file)
        ? []
        : [`${file}: it no longer formats dates itself — remove its exemption`]
    })
    expect(stale).toEqual([])
  })

  it('every exemption is bounded or debt and gives a reason', () => {
    const bad = Object.entries(exemptions()).flatMap(([file, entry]) =>
      (entry.kind === 'bounded' || entry.kind === 'debt') && entry.reason.trim().length > 10
        ? []
        : [`${file}: needs kind "bounded" or "debt" and a reason of more than ten characters`],
    )
    expect(bad).toEqual([])
  })

  it('only ever lowers the debt ceiling', () => {
    const debt = Object.values(exemptions()).filter((e) => e.kind === 'debt').length
    expect(
      debt,
      'A new "debt" exemption is not allowed: use the Timestamp pattern.',
    ).toBeLessThanOrEqual(DEBT_CEILING)
    expect(
      debt,
      `Debt fell to ${debt}: lower DEBT_CEILING in web/src/patterns/ux-dates.test.ts to ${debt}.`,
    ).toBe(DEBT_CEILING)
  })
})
