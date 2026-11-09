import { existsSync, readFileSync, readdirSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'
import { describe, expect, it } from 'vitest'
import { SCANNED, PRINCIPLE, unguardedForms } from './ux-detectors/unsaved-changes'

const SRC = join(__dirname, '..')

const EXEMPTIONS = join(SRC, '..', 'ux-exemptions.json')

const KINDS = ['debt', 'not-a-draft']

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
    return name.endsWith('.tsx') && !/\.(test|stories)\.tsx$/.test(name) ? [full] : []
  })
}

let scanned: Map<string, number[]> | null = null

function offendingFiles(): Map<string, number[]> {
  if (scanned) return scanned
  const found = new Map<string, number[]>()
  for (const dir of SCANNED)
    for (const file of sourceFiles(join(SRC, dir))) {
      const lines = unguardedForms(readFileSync(file, 'utf8'))
      if (lines.length > 0) found.set(relative(SRC, file), lines)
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

describe('unsaved-changes: detector', () => {
  it('flags a hand-built form with onSubmit and no guard', () => {
    expect(
      unguardedForms('export const A = () => <form onSubmit={save}><input /></form>\n'),
    ).toEqual([1])
  })

  it('accepts a form inside a guarded pattern', () => {
    expect(
      unguardedForms(
        'export const A = () => (\n  <DialogShell open actions={null} onDismiss={close}>\n    <form onSubmit={save} />\n  </DialogShell>\n)\n',
      ),
    ).toEqual([])
    expect(
      unguardedForms(
        'export const A = () => <SidePanel open><form onSubmit={save} /></SidePanel>\n',
      ),
    ).toEqual([])
  })

  it('accepts a file marked as hosted in a guarded pattern', () => {
    expect(
      unguardedForms("hostedIn('SidePanel')\nexport const A = () => <form onSubmit={save} />\n"),
    ).toEqual([])
    expect(
      unguardedForms("hostedIn('Popover')\nexport const A = () => <form onSubmit={save} />\n"),
    ).toEqual([2])
  })

  it('accepts a file that renders LeaveGuard or blocks navigation itself', () => {
    expect(
      unguardedForms(
        'export const A = () => <><LeaveGuard dirty={d} /><form onSubmit={save} /></>\n',
      ),
    ).toEqual([])
    expect(
      unguardedForms(
        'export function A() {\n  useBlocker({ shouldBlockFn: () => d })\n  return <form onSubmit={save} />\n}\n',
      ),
    ).toEqual([])
  })

  it('counts a guard only for forms in the same top-level component', () => {
    expect(
      unguardedForms(
        'function Guarded() {\n  return <><LeaveGuard dirty={d} /><form onSubmit={a} /></>\n}\nfunction Other() {\n  return <form onSubmit={b} />\n}\n',
      ),
    ).toEqual([5])
  })

  it('ignores a form without onSubmit and a component named form-like', () => {
    expect(unguardedForms('export const A = () => <form action="/x" />\n')).toEqual([])
    expect(unguardedForms('export const A = () => <Form onSubmit={save} />\n')).toEqual([])
  })
})

describe('unsaved-changes: web/src routes and features', () => {
  it('every hand-built form is guarded, or its file is exempted with a reason', () => {
    const listed = exemptions()
    const missing = [...offendingFiles()].flatMap(([file, lines]) =>
      file in listed
        ? []
        : [
            `${file}: <form onSubmit> at line ${lines.join(', ')} can lose what a person typed. Build it on FormPage, BuilderShell, DialogShell, SidePanel or PanelSteps, or render <LeaveGuard dirty={…} /> — see docs/ux-principles/${PRINCIPLE}.md. A form rendered inside one of those patterns from another file says so with hostedIn('SidePanel') at the top of its file; a search or filter form goes in web/ux-exemptions.json as "not-a-draft".`,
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
        : [`${file}: every form in it is now guarded — remove its exemption`]
    })
    expect(stale).toEqual([])
  })

  it('every exemption has a known kind and gives a reason', () => {
    const bad = Object.entries(exemptions()).flatMap(([file, entry]) =>
      KINDS.includes(entry.kind) && entry.reason.trim().length > 10
        ? []
        : [`${file}: needs kind ${KINDS.join(', ')} and a reason of more than ten characters`],
    )
    expect(bad).toEqual([])
  })

  it('only ever lowers the debt ceiling', () => {
    const debt = Object.values(exemptions()).filter((e) => e.kind === 'debt').length
    expect(debt, 'A new "debt" exemption is not allowed: guard the form.').toBeLessThanOrEqual(
      DEBT_CEILING,
    )
    expect(
      debt,
      `Debt fell to ${debt}: lower DEBT_CEILING in web/src/patterns/ux-unsaved-changes.test.ts to ${debt}.`,
    ).toBe(DEBT_CEILING)
  })
})
