import { existsSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import baseline from '../design-system-baseline.json'
import manifest from '../spa-routes.json'

const WEB = join(__dirname, '..')
const NATIVE_ELEMENT = /<(select|input|button|table|textarea)(\s|>|\/|$)/m

const NATIVE_ELEMENT_FILES = 11
const PAGE_STYLESHEETS = 17

describe('design-system baseline', () => {
  it('lists only files that still render a native form or table element', () => {
    const fixed = baseline.native_elements.filter(
      (file) =>
        !existsSync(join(WEB, file)) || !NATIVE_ELEMENT.test(readFileSync(join(WEB, file), 'utf8')),
    )
    expect(fixed, 'remove these files from design-system-baseline.json').toEqual([])
  })

  it('only shrinks the native-element baseline', () => {
    expect(
      baseline.native_elements.length,
      `the baseline may only shrink; after removing entries lower NATIVE_ELEMENT_FILES to ${baseline.native_elements.length}`,
    ).toBe(NATIVE_ELEMENT_FILES)
  })

  it('refuses a page stylesheet the baseline does not already hold', () => {
    const frozen = baseline.stylesheets as Record<string, string[]>
    const added = manifest.routes.flatMap((route) =>
      ((route as { stylesheets?: string[] }).stylesheets ?? [])
        .filter((sheet) => !(frozen[route.path] ?? []).includes(sheet))
        .map((sheet) => `${route.path} → ${sheet}`),
    )
    expect(
      added,
      'compose the page from @keboola/design components and web/src/patterns instead of page CSS',
    ).toEqual([])
  })

  it('drops a frozen stylesheet once its route stops listing it', () => {
    const current = new Map(
      manifest.routes.map((route) => [
        route.path,
        (route as { stylesheets?: string[] }).stylesheets ?? [],
      ]),
    )
    const stale = Object.entries(baseline.stylesheets as Record<string, string[]>).flatMap(
      ([path, sheets]) =>
        sheets.filter((sheet) => !current.get(path)?.includes(sheet)).map((s) => `${path} → ${s}`),
    )
    expect(stale, 'remove these entries from design-system-baseline.json').toEqual([])
    const total = Object.values(baseline.stylesheets).flat().length
    expect(
      total,
      `the baseline may only shrink; after removing entries lower PAGE_STYLESHEETS to ${total}`,
    ).toBe(PAGE_STYLESHEETS)
  })
})
