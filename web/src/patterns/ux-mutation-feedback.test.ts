import { existsSync, readFileSync, readdirSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'
import { describe, expect, it } from 'vitest'
import {
  MUTATION_CALL,
  SCANNED,
  PRINCIPLE,
  silentMutations,
  vagueSuccessTexts,
} from './ux-detectors/mutation-feedback'

const SRC = join(__dirname, '..')

const EXEMPTIONS = join(SRC, '..', 'ux-exemptions.json')

const DEBT_CEILING = 0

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
    return /\.tsx?$/.test(name) && !/\.(test|stories)\.tsx?$/.test(name) ? [full] : []
  })
}

let scanned: Map<string, number[]> | null = null

function offendingFiles(): Map<string, number[]> {
  if (scanned) return scanned
  const found = new Map<string, number[]>()
  for (const dir of SCANNED)
    for (const file of sourceFiles(join(SRC, dir))) {
      const source = readFileSync(file, 'utf8')
      if (!MUTATION_CALL.test(source)) continue
      const lines = silentMutations(source, file.endsWith('.tsx'))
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

describe('mutation-feedback: detector', () => {
  it('flags a mutation that says nothing on success', () => {
    expect(
      silentMutations(`const save = useMutation({ mutationFn: api.save, onSuccess: refresh })`),
    ).toEqual([1])
    expect(silentMutations(`const save = useMutation({ mutationFn: api.save })`)).toEqual([1])
  })

  it('accepts a declared success or a toast in onSuccess', () => {
    const source = `const a = useMutation({ mutationFn: f, meta: { success: 'Runtime settings saved.' } })
const b = useMutation({ mutationFn: f, meta: { success: { inPlace: true } } })
const c = useMutation({ mutationFn: f, onSuccess: () => toast.success('Agent saved.') })
const d = useMutation({ mutationFn: f, onSuccess: () => { close(); flashToast('Done') } })`
    expect(silentMutations(source)).toEqual([])
  })

  it('does not count an error toast as success feedback', () => {
    const source = `const a = useMutation({ mutationFn: f, onSuccess: (r) => r.ok || toast.error('No') })
const b = useMutation({ mutationFn: f, onSuccess: () => toast('Failed', 'error') })`
    expect(silentMutations(source)).toEqual([1, 2])
  })

  it('flags options it cannot read', () => {
    expect(silentMutations(`const save = useMutation(options)`)).toEqual([1])
  })
})

describe('mutation-feedback: success says what was saved', () => {
  it('flags a bare success message wherever it is shown as one', () => {
    const source = `const a = useMutation({ mutationFn: f, meta: { success: 'Saved.' } })
const b = useMutation({ mutationFn: f, meta: { success: (r) => (r.ok ? 'Updated.' : 'Gone.') } })
toast('Saved', 'success')
toast.success('Changes saved.')
flashToast(pending ? 'Sent for review.' : 'Saved.', 'success')
setMessage({ ok: true, text: draft ? 'Saved.' : 'Model saved.' })
setMessage({ tone: 'neutral', text: failure ?? 'Changes saved.' })
const saveConfig = async () => { await put(); return 'Saved.' }
const savedToastText = (shared) => (shared ? 'Saved. Everyone sees it.' : 'Saved.')
await save(body, 'Saved')`
    expect(vagueSuccessTexts(source)).toEqual([1, 2, 3, 4, 5, 6, 7, 8, 9, 10])
  })

  it('leaves named successes, failures and inline status labels alone', () => {
    const source = `toast('Runtime settings saved.', 'success')
toast.error('Saved')
setMessage({ ok: false, text: 'Saved.' })
setMessage({ tone: 'warn', text: 'Saved.' })
const LABELS = { saving: 'Saving…', saved: 'Saved' }
function savedWord(status) { return status.state === 'saved' ? 'Saved' : 'Saving…' }
const columns = ['Change', 'By', 'Saved']
const steps = { save: ['Saving', 'Saved'] }
const view = <Badge label={stored ? 'Saved' : 'Not set'}>Saved</Badge>`
    expect(vagueSuccessTexts(source)).toEqual([])
  })

  it('no success message in routes and features is a bare "Saved"', () => {
    const offending = SCANNED.flatMap((dir) =>
      sourceFiles(join(SRC, dir)).flatMap((file) => {
        const lines = vagueSuccessTexts(readFileSync(file, 'utf8'), file.endsWith('.tsx'))
        return lines.length > 0
          ? [
              `${relative(SRC, file).split('\\').join('/')}: line ${lines.join(', ')} says only that something was saved. Name what was saved ("Runtime settings saved.") — see docs/ux-principles/${PRINCIPLE}.md.`,
            ]
          : []
      }),
    )
    expect(offending).toEqual([])
  })
})

describe('mutation-feedback: web/src routes and features', () => {
  it('every mutation declares its success feedback, or its file is exempted', () => {
    const listed = exemptions()
    const missing = [...offendingFiles()].flatMap(([file, lines]) =>
      file in listed && lines.length <= (listed[file]?.count ?? 0)
        ? []
        : [
            `${file}: useMutation at line ${lines.join(', ')} declares no success feedback. Add meta: { success: 'What happened.' } for a toast, meta: { success: { inPlace: true } } when the page visibly changes, or a toast in onSuccess — see docs/ux-principles/${PRINCIPLE}.md.`,
          ],
    )
    expect(missing).toEqual([])
  })

  it('no exemption outlives its need', () => {
    const offending = offendingFiles()
    const stale = Object.keys(exemptions()).flatMap((file) => {
      if (!existsSync(join(SRC, file)))
        return [`${file}: the file no longer exists — remove its exemption`]
      const left = offending.get(file)?.length ?? 0
      if (left === 0)
        return [`${file}: every mutation in it now declares its success — remove its exemption`]
      return left < (exemptions()[file]?.count ?? 0)
        ? [`${file}: only ${left} silent mutations left — lower its count to ${left}`]
        : []
    })
    expect(stale).toEqual([])
  })

  it('every exemption is debt with a count and gives a reason', () => {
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
    expect(
      debt,
      'A new "debt" exemption is not allowed: declare the success feedback.',
    ).toBeLessThanOrEqual(DEBT_CEILING)
    expect(
      debt,
      `Debt fell to ${debt}: lower DEBT_CEILING in web/src/patterns/ux-mutation-feedback.test.ts to ${debt}.`,
    ).toBe(DEBT_CEILING)
  })
})
