import { existsSync, readFileSync, readdirSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'
import { describe, expect, it } from 'vitest'
import { SCANNED, PRINCIPLE, type Finding, handMadeNewTabs } from './ux-detectors/external-links'

const SRC = join(__dirname, '..')

const EXEMPTIONS = join(SRC, '..', 'ux-exemptions.json')

const DEBT_CEILING = 44

interface Exemption {
  kind: string
  reason: string
  count?: number
}

function sourceFiles(dir: string): string[] {
  if (!existsSync(dir)) return []
  return readdirSync(dir).flatMap((name) => {
    const full = join(dir, name)
    if (statSync(full).isDirectory()) return sourceFiles(full)
    return name.endsWith('.tsx') && !/\.(test|stories)\.tsx$/.test(name) ? [full] : []
  })
}

let scanned: Map<string, Finding[]> | null = null

function offendingFiles(): Map<string, Finding[]> {
  if (scanned) return scanned
  const found = new Map<string, Finding[]>()
  for (const dir of SCANNED)
    for (const file of sourceFiles(join(SRC, dir))) {
      const source = readFileSync(file, 'utf8')
      if (!source.includes('_blank') && !source.includes('@keboola/design')) continue
      const hits = handMadeNewTabs(source)
      if (hits.length > 0) found.set(relative(SRC, file).split('\\').join('/'), hits)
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

describe('external-links-say-so: detector', () => {
  it('flags a hand-made new-tab link and the design-system Link', () => {
    const source = `import { Link } from '@keboola/design'
const A = () => <>
  <a href={u} target="_blank">x</a>
  <Link href={u}>y</Link>
  <AppLink href={u} {...{ target: '_blank' }}>z</AppLink>
</>`
    expect(handMadeNewTabs(source)).toEqual([
      { what: '<a target="_blank">', line: 3 },
      { what: '<Link> from @keboola/design', line: 4 },
      { what: "an object with target: '_blank'", line: 5 },
    ])
  })

  it('accepts AppLink external and the router Link', () => {
    const source = `import { Link } from '@tanstack/react-router'
const A = () => <>
  <AppLink href={u} external>x</AppLink>
  <Link to="/a">y</Link>
</>`
    expect(handMadeNewTabs(source)).toEqual([])
  })
})

describe('external-links-say-so: web/src routes and features', () => {
  it('a link that opens a new tab is AppLink external, or the file is debt', () => {
    const listed = exemptions()
    const missing = [...offendingFiles()].flatMap(([file, hits]) =>
      hits.length <= (listed[file]?.count ?? 0)
        ? []
        : [
            `${file}: ${hits.map((h) => `${h.what} at line ${h.line}`).join(', ')}. Use <AppLink href={url} external> — it opens a new tab, sets rel and shows the ↗ mark — see docs/ux-principles/${PRINCIPLE}.md.`,
          ],
    )
    expect(missing).toEqual([])
  })

  it('no exemption outlives its need', () => {
    const offending = offendingFiles()
    const stale = Object.entries(exemptions()).flatMap(([file, entry]) => {
      const left = offending.get(file)?.length ?? 0
      if (left === 0) return [`${file}: nothing left to exempt — remove its exemption`]
      return left < (entry.count ?? 0)
        ? [`${file}: only ${left} left — lower its count to ${left}`]
        : []
    })
    expect(stale).toEqual([])
  })

  it('every exemption is debt with a count and a reason', () => {
    const bad = Object.entries(exemptions()).flatMap(([file, entry]) =>
      entry.kind === 'debt' && (entry.count ?? 0) > 0 && entry.reason.trim().length > 10
        ? []
        : [
            `${file}: needs kind "debt", a count above zero and a reason of more than ten characters`,
          ],
    )
    expect(bad).toEqual([])
  })

  it('only ever lowers the debt ceiling', () => {
    const debt = Object.values(exemptions()).reduce((sum, e) => sum + (e.count ?? 0), 0)
    expect(debt).toBeLessThanOrEqual(DEBT_CEILING)
    expect(
      debt,
      `Debt fell to ${debt}: lower DEBT_CEILING in web/src/patterns/ux-external-links.test.ts to ${debt}.`,
    ).toBe(DEBT_CEILING)
  })
})
