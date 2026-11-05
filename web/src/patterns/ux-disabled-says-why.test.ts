import { existsSync, readFileSync, readdirSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'
import { describe, expect, it } from 'vitest'
import {
  SCANNED,
  PRINCIPLE,
  type Offender,
  disabledWithoutReason,
  disabledActionObjectsWithoutReason,
} from './ux-detectors/disabled-says-why'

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
    return name.endsWith('.tsx') && !/\.(test|stories)\.tsx$/.test(name) ? [full] : []
  })
}

let scanned: Map<string, Offender[]> | undefined

function offendingFiles(): Map<string, Offender[]> {
  if (scanned) return scanned
  const found = new Map<string, Offender[]>()
  for (const dir of SCANNED)
    for (const file of sourceFiles(join(SRC, dir))) {
      const source = readFileSync(file, 'utf8')
      if (!source.includes('disabled')) continue
      const offenders = [
        ...disabledWithoutReason(source),
        ...disabledActionObjectsWithoutReason(source),
      ]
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

describe('disabled-says-why: detector', () => {
  it('flags a button disabled for missing input with no reason', () => {
    const source = `const A = () => <Button disabled={!name.trim()}>Save</Button>`
    expect(disabledWithoutReason(source)).toEqual([{ tag: 'Button', line: 1 }])
  })

  it('flags a condition mixed with a pending flag', () => {
    const source = `const A = () => <Button disabled={save.isPending || !valid}>Save</Button>`
    expect(disabledWithoutReason(source)).toEqual([{ tag: 'Button', line: 1 }])
  })

  it('accepts a button disabled only while an operation runs', () => {
    const source = `const A = () => <>
  <Button disabled={busy}>Save</Button>
  <Button disabled={save.isPending || remove.isPending}>Save</Button>
  <Button disabled={deciding === rule.id}>Approve</Button>
  <Button disabled={state === 'pending'}>Retry</Button>
</>`
    expect(disabledWithoutReason(source)).toEqual([])
  })

  it('accepts a disabledReason beside any disabled', () => {
    const source = `const A = () => <Button disabled={busy} disabledReason={valid ? undefined : 'Enter a name'}>Save</Button>`
    expect(disabledWithoutReason(source)).toEqual([])
  })

  it('checks wrappers named *Button, native buttons and menu items', () => {
    const source = `const A = () => <>
  <SaveButton disabled={!ready} />
  <button disabled={locked}>x</button>
  <DropdownMenu.Item disabled={nested}>Indent</DropdownMenu.Item>
  <IconButton label="x" disabled />
</>`
    expect(disabledWithoutReason(source)).toEqual([
      { tag: 'SaveButton', line: 2 },
      { tag: 'button', line: 3 },
      { tag: 'DropdownMenu.Item', line: 4 },
      { tag: 'IconButton', line: 5 },
    ])
  })

  it('accepts a title on a native button or a menu item, where the browser shows it', () => {
    const source = `const A = () => <DropdownMenu.Item disabled={nested} title="Not inside a table">Table</DropdownMenu.Item>`
    expect(disabledWithoutReason(source)).toEqual([])
  })

  it('ignores inputs and a literal false', () => {
    const source = `const A = () => <>
  <TextInput disabled={!editable} />
  <Button disabled={false}>Go</Button>
</>`
    expect(disabledWithoutReason(source)).toEqual([])
  })
})

describe('disabled-says-why: action objects', () => {
  it('flags a row action or menu item disabled for a state with no reason', () => {
    const source = `const items = [
  { label: 'Transfer', disabled: row.kind === 'linked', onSelect: () => go(row) },
  { label: 'Compare', disabled: same, onClick: compare },
]`
    expect(disabledActionObjectsWithoutReason(source)).toEqual([
      { tag: 'action object', line: 2 },
      { tag: 'action object', line: 3 },
    ])
  })

  it('accepts an in-progress flag, a disabledReason or a title', () => {
    const source = `const items = [
  { label: 'Run now', disabled: runPending(s), onSelect: run },
  { label: 'Pause', disabled: state.switching.includes(row.id), onClick: pause },
  { label: 'Restore', disabled: restoring !== null, onClick: restore },
  { label: 'Run', disabled: runNow.isPending && runNow.variables?.id === s.id, onClick: run },
  { label: 'Remove', disabled: dirty, disabledReason: dirty ? 'Save first' : undefined, onSelect: remove },
  { label: 'Bind', disabled: !configured, title: 'Link a repository first', onClick: bind },
]`
    expect(disabledActionObjectsWithoutReason(source)).toEqual([])
  })

  it('ignores objects that are not actions', () => {
    const source = `const options = [{ value: 'loading', label: 'Loading…', disabled: true }]`
    expect(disabledActionObjectsWithoutReason(source)).toEqual([])
  })
})

describe('disabled-says-why: web/src routes and features', () => {
  it('every disabled action says why, or its file is exempted with a reason', () => {
    const listed = exemptions()
    const missing = [...offendingFiles()].flatMap(([file, offenders]) =>
      file in listed
        ? []
        : [
            `${file}: ${offenders.map((o) => `${o.tag} at line ${o.line}`).join(', ')} is disabled with no reason. Keep \`disabled\` for an operation in progress and pass \`disabledReason\` for anything else (missing input, permission, state) — see docs/ux-principles/${PRINCIPLE}.md.`,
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
        : [`${file}: every disabled action in it now says why — remove its exemption`]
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
      'A new "debt" exemption is not allowed: give the action a disabledReason.',
    ).toBeLessThanOrEqual(DEBT_CEILING)
    expect(
      debt,
      `Debt fell to ${debt}: lower DEBT_CEILING in web/src/patterns/ux-disabled-says-why.test.ts to ${debt}.`,
    ).toBe(DEBT_CEILING)
  })
})
