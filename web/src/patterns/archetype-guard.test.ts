import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'
import { describe, expect, it } from 'vitest'
import { ARCHETYPES } from './index'
import bespoke from './bespoke.json'
import { archetypeBindings, rootTags } from '../build-plugins/route-archetype'

const ROUTES = join(__dirname, '..', 'routes')

function routeFiles(dir = ROUTES): string[] {
  return readdirSync(dir).flatMap((name) => {
    const full = join(dir, name)
    if (statSync(full).isDirectory()) return routeFiles(full)
    return name.endsWith('.tsx') && !name.endsWith('.test.tsx') && name !== '__root.tsx'
      ? [full]
      : []
  })
}

describe('archetype guard', () => {
  it('every route renders exactly one archetype at its root, or is allowlisted with a reason', () => {
    const offenders = routeFiles().flatMap((file) => {
      const rel = relative(ROUTES, file)
      if (rel in bespoke.routes) return []
      const source = readFileSync(file, 'utf8')
      if (!/\bcomponent\s*:/.test(source) && /\bthrow redirect\(/.test(source)) return []
      const tags = rootTags(source)
      const bindings = archetypeBindings(source)
      const ok =
        tags.length > 0 &&
        tags.every((t) => (ARCHETYPES as readonly string[]).includes(bindings.get(t) ?? ''))
      return ok
        ? []
        : [
            `${rel}: root is ${tags.join(', ') || 'nothing'} — compose IndexPage/DetailPage imported from patterns (FormPage from patterns/FormPage, SettingsOverview/SettingsArea from their own files), and declare no local component of that name (see .claude/rules/frontend-patterns.md)`,
          ]
    })
    expect(offenders).toEqual([])
  })
  it('every bespoke entry names a file that exists and gives a reason', () => {
    for (const [rel, reason] of Object.entries(bespoke.routes)) {
      expect(statSync(join(ROUTES, rel)).isFile()).toBe(true)
      expect(String(reason).trim().length).toBeGreaterThan(10)
    }
  })
  it('rejects a route whose root is a hand-built element', () => {
    expect(
      rootTags(
        `const Route = createFileRoute('/x')({ component: X }); function X() { return <div/> }`,
      ),
    ).toEqual(['div'])
  })
  it('does not take a local component for the archetype it is named after', () => {
    const impostor = `const Route = createFileRoute('/x')({ component: X })
      function IndexPage() { return <div><table /></div> }
      function X() { return <IndexPage /> }`
    expect(rootTags(impostor)).toEqual(['IndexPage'])
    expect(archetypeBindings(impostor).has('IndexPage')).toBe(false)
  })
  it('resolves an archetype imported from patterns, under an alias too', () => {
    const bindings = archetypeBindings(
      `import { IndexPage, IndexPage as Listing } from '../../patterns'\nimport { Other } from './IndexPage'`,
    )
    expect(bindings.get('IndexPage')).toBe('IndexPage')
    expect(bindings.get('Listing')).toBe('IndexPage')
    expect(bindings.has('Other')).toBe(false)
  })
  it('resolves FormPage from its own entry, which keeps the form runtime out of the shared chunk', () => {
    const bindings = archetypeBindings(
      `import { FormPage } from '../../patterns/FormPage'\nimport { DetailPage } from './patterns/DetailPage'`,
    )
    expect(bindings.get('FormPage')).toBe('FormPage')
    expect(bindings.has('DetailPage')).toBe(false)
  })
  it('resolves ProseView and BuilderShell from their own entries, which keep their runtimes out of the shared chunk', () => {
    const bindings = archetypeBindings(`import { ProseView } from '../../patterns/ProseView'`)
    expect(bindings.get('ProseView')).toBe('ProseView')
    const builder = archetypeBindings(`import { BuilderShell } from '../../patterns/BuilderShell'`)
    expect(builder.get('BuilderShell')).toBe('BuilderShell')
  })
  it('drops an imported archetype the file also declares, at any depth', () => {
    // Deliberately scope-blind: a nested `IndexPage` shadows the import only inside its own
    // function, but the guard rejects the file rather than resolve scopes. The fix is a rename.
    const shadowed = `import { IndexPage } from '../../patterns'
      const Route = createFileRoute('/x')({ component: X })
      function helper() { const IndexPage = () => null; return IndexPage }
      function X() { return <IndexPage /> }`
    expect(rootTags(shadowed)).toEqual(['IndexPage'])
    expect(archetypeBindings(shadowed).has('IndexPage')).toBe(false)
  })
})
