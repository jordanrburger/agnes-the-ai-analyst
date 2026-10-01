// @vitest-environment node
import { ESLint } from 'eslint'
import { join, relative } from 'node:path'
import { describe, expect, it } from 'vitest'
import baseline from '../design-system-baseline.json'
import manifest from '../spa-routes.json'

const WEB = join(__dirname, '..')
const NATIVE_ELEMENTS = 23
const PAGE_STYLESHEETS = 17

const nativeElementCounts = baseline.native_elements as Record<string, number>

async function countNativeElements(files: string[]) {
  const probe = join(WEB, 'src/features/probe/probe.tsx')
  const { rules } = await new ESLint({ cwd: WEB }).calculateConfigForFile(probe)
  const eslint = new ESLint({
    cwd: WEB,
    overrideConfig: { rules: { 'no-restricted-syntax': rules['no-restricted-syntax'] } },
  })
  const results = await eslint.lintFiles(files)
  return Object.fromEntries(
    results.map((result) => [
      relative(WEB, result.filePath),
      result.messages.filter((m) => m.message.includes('instead of a native')).length,
    ]),
  )
}

describe('design-system baseline', () => {
  it('holds exactly the native form and table elements each listed file still renders', async () => {
    const found = await countNativeElements(Object.keys(nativeElementCounts))
    expect(
      found,
      'a new native element is refused; after removing one lower its count, and drop the file at 0',
    ).toEqual(nativeElementCounts)
  })

  it('only shrinks the native-element baseline', () => {
    const total = Object.values(nativeElementCounts).reduce((sum, n) => sum + n, 0)
    expect(
      total,
      `the baseline may only shrink; after removing entries lower NATIVE_ELEMENTS to ${total}`,
    ).toBe(NATIVE_ELEMENTS)
  })

  it('refuses page CSS imported statically or dynamically', async () => {
    const eslint = new ESLint({ cwd: WEB })
    const results = await eslint.lintText(
      "import './page.css'\nexport const load = () => import('./page.css?inline')\n",
      { filePath: join(WEB, 'src/features/probe/probe.ts') },
    )
    expect(results[0]?.messages.map((m) => m.ruleId)).toEqual([
      'no-restricted-syntax',
      'no-restricted-syntax',
    ])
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
