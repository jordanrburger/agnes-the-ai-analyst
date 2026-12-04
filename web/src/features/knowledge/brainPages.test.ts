import { readdirSync, statSync } from 'node:fs'
import { join, relative, sep } from 'node:path'
import { describe, expect, it } from 'vitest'
import { BRAIN_PAGES, onMap, ownerOf } from './brainPages'

const ROUTES = join(__dirname, '..', '..', 'routes')

function routeFiles(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const full = join(dir, name)
    if (statSync(full).isDirectory()) return routeFiles(full)
    return name.endsWith('.tsx') && !name.endsWith('.test.tsx') ? [full] : []
  })
}

function routePath(file: string): string {
  const parts = relative(ROUTES, file)
    .replace(/\.tsx$/, '')
    .split(sep)
  if (parts[parts.length - 1] === 'index') parts.pop()
  return `/${parts.join('/')}`
}

const BRAIN_ROUTES = [
  ...routeFiles(join(ROUTES, 'knowledge')).map(routePath),
  ...routeFiles(join(ROUTES, 'brain')).map(routePath),
  '/settings/memory',
  '/memory/items',
  '/admin/brain',
]

describe('Brain page registry', () => {
  it('owns every Brain route', () => {
    expect(BRAIN_ROUTES.filter((path) => !ownerOf(path))).toEqual([])
  })

  it('puts every page that is not hidden on a map, except the pages that draw one', () => {
    expect(
      BRAIN_PAGES.filter((page) => !page.hidden && !page.home && !onMap(page)).map((p) => p.id),
    ).toEqual([])
  })

  it('puts every main and stores menu page on the map', () => {
    expect(
      BRAIN_PAGES.filter(
        (page) => (page.menu === 'main' || page.menu === 'stores') && !page.home && !onMap(page),
      ).map((p) => p.id),
    ).toEqual([])
  })

  it('gives every hidden page a reason and keeps it off the menu', () => {
    for (const page of BRAIN_PAGES.filter((p) => p.hidden !== undefined)) {
      expect(page.hidden!.trim().length).toBeGreaterThan(10)
      expect(page.menu).toBeUndefined()
    }
  })
})
