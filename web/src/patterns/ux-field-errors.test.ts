import { existsSync, readFileSync, readdirSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'
import { describe, expect, it } from 'vitest'

const SRC = join(__dirname, '..')
const EXEMPTIONS = join(SRC, '..', 'ux-exemptions.json')
const SCANNED = ['routes', 'features']
const PRINCIPLE = 'field-errors-at-the-field'
const DEBT_CEILING = 8
const FIELD = /<(TextInput|TextField|PasswordInput|NumberField|NumberInput|Textarea)\b/g
const SENDS = /\buseMutation\b|\.mutate\(|\bmutateAsync\(/
const PLACES = /\b(placeErrors|FormPage|useFormSections)\b/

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

export function unplacedForm(source: string): boolean {
  return (source.match(FIELD)?.length ?? 0) >= 2 && SENDS.test(source) && !PLACES.test(source)
}

let scanned: Set<string> | null = null

function offendingFiles(): Set<string> {
  if (scanned) return scanned
  const found = new Set<string>()
  for (const dir of SCANNED)
    for (const file of sourceFiles(join(SRC, dir)))
      if (unplacedForm(readFileSync(file, 'utf8')))
        found.add(relative(SRC, file).split('\\').join('/'))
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

describe('field-errors-at-the-field: detector', () => {
  it('flags a form with several fields that sends a request and places no error', () => {
    const source = `const A = () => {
  const save = useMutation({ mutationFn })
  return <><TextInput id="a" /><Textarea id="b" /></>
}`
    expect(unplacedForm(source)).toBe(true)
  })

  it('accepts placeErrors, FormPage, a single field or no request', () => {
    const base = `<TextInput id="a" /><Textarea id="b" />`
    expect(unplacedForm(`useMutation(); placeErrors(e, {}); ${base}`)).toBe(false)
    expect(unplacedForm(`useMutation(); <FormPage />`)).toBe(false)
    expect(unplacedForm(`useMutation(); <TextInput id="a" />`)).toBe(false)
    expect(unplacedForm(base)).toBe(false)
  })
})

describe('field-errors-at-the-field: web/src routes and features', () => {
  it('a hand-built form places server errors at its fields, or the file is debt', () => {
    const listed = exemptions()
    const missing = [...offendingFiles()].flatMap((file) =>
      listed[file]
        ? []
        : [
            `${file}: a form with several fields that sends a request shows every server error in one place. Map them with placeErrors(error, { field: [codes] }) from api/errorMessages and render at(field) in the field's FormGroup — see docs/ux-principles/${PRINCIPLE}.md.`,
          ],
    )
    expect(missing).toEqual([])
  })

  it('no exemption outlives its need', () => {
    const offending = offendingFiles()
    const stale = Object.keys(exemptions()).flatMap((file) =>
      offending.has(file) ? [] : [`${file}: nothing left to exempt — remove its exemption`],
    )
    expect(stale).toEqual([])
  })

  it('every exemption is debt with a count and a reason', () => {
    const bad = Object.entries(exemptions()).flatMap(([file, entry]) =>
      entry.kind === 'debt' && entry.count === 1 && entry.reason.trim().length > 10
        ? []
        : [`${file}: needs kind "debt", count 1 and a reason of more than ten characters`],
    )
    expect(bad).toEqual([])
  })

  it('only ever lowers the debt ceiling', () => {
    const debt = Object.values(exemptions()).reduce((sum, e) => sum + (e.count ?? 0), 0)
    expect(debt).toBeLessThanOrEqual(DEBT_CEILING)
    expect(
      debt,
      `Debt fell to ${debt}: lower DEBT_CEILING in web/src/patterns/ux-field-errors.test.ts to ${debt}.`,
    ).toBe(DEBT_CEILING)
  })
})
