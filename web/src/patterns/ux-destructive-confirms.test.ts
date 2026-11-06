import { existsSync, readFileSync, readdirSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'
import { describe, expect, it } from 'vitest'
import {
  SCANNED,
  PRINCIPLE,
  SENDS_DELETE,
  destructiveNames,
  importsOf,
  triggers,
  resolveImport,
} from './ux-detectors/destructive-confirms'

const SRC = join(__dirname, '..')

const EXEMPTIONS = join(SRC, '..', 'ux-exemptions.json')

const KINDS = ['undo', 'reversible', 'internal', 'delegated', 'debt']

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
    return /\.tsx?$/.test(name) && !/\.(test|stories)\.tsx?$/.test(name) ? [full] : []
  })
}

let scanned: Map<string, string[]> | undefined

function unconfirmedFiles(): Map<string, string[]> {
  if (scanned) return scanned
  const files = SCANNED.flatMap((dir) => sourceFiles(join(SRC, dir)))
  const text = new Map(files.map((file) => [file, readFileSync(file, 'utf8')]))
  const destructive = new Map<string, Set<string>>()
  for (const [file, source] of text)
    if (SENDS_DELETE.test(source))
      destructive.set(file, destructiveNames(source, file.endsWith('.tsx')))
  const found = new Map<string, string[]>()
  for (const [file, source] of text) {
    if (!file.endsWith('.tsx')) continue
    const imported = importsOf(source).flatMap(({ specifier, names }) => {
      const target = resolveImport(file, specifier)
      const set = target && destructive.get(target)
      return set ? [{ names, destructive: set }] : []
    })
    const hit = triggers(source, imported)
    if (hit.length > 0) found.set(relative(SRC, file).split('\\').join('/'), hit)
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

describe('destructive-confirms: detector', () => {
  it('names every function around a DELETE request', () => {
    const source = `export function makeApi(api: A) {
  return {
    remove: (id: string) => unwrap(api.DELETE('/api/x/{id}', { params: { path: { id } } })),
    list: () => unwrap(api.GET('/api/x')),
  }
}`
    const names = destructiveNames(source)
    expect(names.has('remove')).toBe(true)
    expect(names.has('makeApi')).toBe(false)
    expect(names.has('list')).toBe(false)
  })

  it('reads a .ts module with a generic arrow function', () => {
    const source = `const wrap = async <T>(call: Promise<T>): Promise<T> => call
export const make = (api: A) => ({ drop: (id: string) => wrap(api.DELETE('/api/x/{id}')) })`
    expect(destructiveNames(source, false).has('drop')).toBe(true)
  })

  it('counts a raw fetch with method DELETE', () => {
    for (const quote of [`'`, '"', '`']) {
      const source = `export const drop = (id: string) => fetch(url(id), { method: ${quote}DELETE${quote} })`
      expect(SENDS_DELETE.test(source)).toBe(true)
      expect(destructiveNames(source).has('drop')).toBe(true)
    }
  })

  it('flags a component that calls a destructive method of an imported API', () => {
    const imported = [{ names: ['makeApi'], destructive: new Set(['remove']) }]
    expect(triggers('const go = () => client.remove(id)', imported)).toEqual(['remove'])
    expect(
      triggers('const go = () => client.list()', [{ names: [], destructive: new Set(['remove']) }]),
    ).toEqual([])
  })

  it('flags a component that sends the DELETE itself', () => {
    expect(triggers("const go = () => api.DELETE('/api/x')", [])).toEqual(['go'])
  })

  it('counts a POST marked irreversible at its definition', () => {
    const source = `export const make = (api: A) => ({
  purge: (id: string) => irreversible(api.POST('/api/x/{id}/purge')),
  rename: (id: string) => unwrap(api.POST('/api/x/{id}/rename')),
})`
    expect(SENDS_DELETE.test(source)).toBe(true)
    const names = destructiveNames(source, false)
    expect(names.has('purge')).toBe(true)
    expect(names.has('rename')).toBe(false)
    const imported = [{ names: ['make'], destructive: names }]
    expect(triggers('const go = () => client.purge(id)', imported)).toEqual(['purge'])
  })

  it('flags a second destructive action that a ConfirmAction in the same file does not reach', () => {
    const imported = [{ names: [], destructive: new Set(['remove', 'revoke']) }]
    const source = `const A = () => <>
  <ConfirmAction onConfirm={() => client.remove(id)} />
  <Button onClick={() => client.revoke(id)}>Revoke</Button>
</>`
    expect(triggers(source, imported)).toEqual(['revoke'])
  })

  it('follows onConfirm into an action object whose method the mutation calls', () => {
    const imported = [{ names: [], destructive: new Set(['discard']) }]
    const source = `function useActs() {
  const acts = [{ label: 'Discard', submit: () => client.discard(id) }]
  const run = useMutation({ mutationFn: (act) => act.submit() })
  return <ConfirmAction onConfirm={() => run.mutate(asking)} />
}`
    expect(triggers(source, imported)).toEqual([])
  })

  it('does not trust a method name that is also called outside a confirm', () => {
    const imported = [{ names: [], destructive: new Set(['discard']) }]
    const source = `function useActs() {
  const acts = [{ label: 'Discard', submit: () => client.discard(id) }]
  const run = useMutation({ mutationFn: (act) => act.submit() })
  return <>
    <ConfirmAction onConfirm={() => run.mutate(asking)} />
    <Button onClick={() => acts[0].submit()}>Discard now</Button>
  </>
}`
    expect(triggers(source, imported)).toEqual(['discard'])
  })

  it('follows onConfirm through the handler and mutation it calls', () => {
    const imported = [{ names: [], destructive: new Set(['removeSecret', 'disconnect']) }]
    const source = `function Card() {
  const confirm = (kind) => (kind === 'remove' ? client.removeSecret(id) : client.disconnect(id))
  const drop = useMutation({ mutationFn: () => client.removeSecret(other) })
  return <>
    <ConfirmAction onConfirm={() => void confirm(pending)} />
    <ConfirmAction onConfirm={() => drop.mutate()} />
  </>
}`
    expect(triggers(source, imported)).toEqual([])
  })
})

describe('destructive-confirms: web/src routes and features', () => {
  it('every component that deletes asks first, or its file is exempted with a reason', () => {
    const listed = exemptions()
    const missing = [...unconfirmedFiles()].flatMap(([file, names]) =>
      file in listed
        ? []
        : [
            `${file}: triggers ${names.join(', ')} without a ConfirmAction that reaches it. Ask first with ConfirmAction, naming the object and what is lost — see docs/ux-principles/${PRINCIPLE}.md. Only an action with an Undo toast, one the person reverses in place, or a cleanup the person did not start may be added to web/ux-exemptions.json.`,
          ],
    )
    expect(missing).toEqual([])
  })

  it('no exemption outlives its need', () => {
    const unconfirmed = unconfirmedFiles()
    const stale = Object.keys(exemptions()).flatMap((file) => {
      if (!existsSync(join(SRC, file)))
        return [`${file}: the file no longer exists — remove its exemption`]
      return unconfirmed.has(file)
        ? []
        : [`${file}: it now asks first or deletes nothing — remove its exemption`]
    })
    expect(stale).toEqual([])
  })

  it(`every exemption is ${KINDS.join(', ')} and gives a reason`, () => {
    const bad = Object.entries(exemptions()).flatMap(([file, entry]) =>
      KINDS.includes(entry.kind) && entry.reason.trim().length > 10
        ? []
        : [`${file}: needs kind ${KINDS.join(' | ')} and a reason of more than ten characters`],
    )
    expect(bad).toEqual([])
  })

  it('only ever lowers the debt ceiling', () => {
    const debt = Object.values(exemptions()).filter((e) => e.kind === 'debt').length
    expect(debt, 'A new "debt" exemption is not allowed: ask first.').toBeLessThanOrEqual(
      DEBT_CEILING,
    )
    expect(
      debt,
      `Debt fell to ${debt}: lower DEBT_CEILING in web/src/patterns/ux-destructive-confirms.test.ts to ${debt}.`,
    ).toBe(DEBT_CEILING)
  })
})
