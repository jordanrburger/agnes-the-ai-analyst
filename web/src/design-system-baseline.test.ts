import { ESLint } from 'eslint'
import { join, relative } from 'node:path'
import { describe, expect, it } from 'vitest'
import baseline from '../design-system-baseline.json'
import { routeRecords } from '../gates/lib/pageRegistry'

const manifest = { routes: routeRecords() }

const WEB = join(__dirname, '..')
const NATIVE_ELEMENT_CEILING: Record<string, number> = {
  'src/features/knowledge-digests/EditDigestModal.tsx': 6,
  'src/features/knowledge-digests/columns.tsx': 2,
  'src/features/mcp-sources/columns.tsx': 2,
  'src/features/store-lint/Toolbar.tsx': 2,
  'src/features/store-lint/columns.tsx': 1,
  'src/features/store-submissions/FilterBar.tsx': 3,
  'src/features/store-submissions/Pagination.tsx': 2,
  'src/features/store-submissions/columns.tsx': 1,
  'src/features/studio-suggestions/columns.tsx': 2,
  'src/features/tokens/columns.tsx': 1,
}
const PAGE_STYLESHEETS = 13
const PATTERN_STYLESHEETS = new Set(['css/filter_toolbar.css'])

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

  it('only shrinks the native-element baseline, file by file', () => {
    const grown = Object.entries(nativeElementCounts)
      .filter(([file, n]) => n > (NATIVE_ELEMENT_CEILING[file] ?? 0))
      .map(([file, n]) => `${file}: ${n} > ${NATIVE_ELEMENT_CEILING[file] ?? 0}`)
    expect(
      grown,
      'a file may not join the baseline or raise its count; compose it from @keboola/design and web/src/patterns',
    ).toEqual([])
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

  it('refuses a grey badge only where gray can become its colour', async () => {
    const eslint = new ESLint({ cwd: WEB })
    const cases = [
      ['<Badge color="gray" />', 1],
      ["<Badge color={'gray'} />", 1],
      ['<Badge color={`gray`} />', 1],
      ["<Badge color={on ? 'gray' : 'green'} />", 1],
      ["<Badge color={on ? 'green' : off ? 'blue' : 'gray'} />", 1],
      ["<Badge color={tone || 'gray'} />", 1],
      ["<Badge color={enabled ? tone || 'gray' : 'blue'} />", 1],
      ["<Badge color={(tone ?? (on ? 'green' : 'gray')) as string} />", 1],
      ['<Badge color="gray-inverse" />', 0],
      ['<Badge color={tone} />', 0],
      ["<Badge color={tone === 'gray' ? 'gray-inverse' : 'blue-inverse'} />", 0],
      ["<Badge color={toneOf('gray')} />", 0],
    ] as const
    const found = await Promise.all(
      cases.map(async ([jsx]) => {
        const [result] = await eslint.lintText(
          `import { Badge } from '@keboola/design'\nexport const P = ({ on, off, enabled, tone, toneOf }: any) => ${jsx}\n`,
          { filePath: join(WEB, 'src/features/probe/Probe.tsx') },
        )
        return result?.messages.filter((m) => m.ruleId === 'agnes/no-low-contrast-badge').length
      }),
    )
    expect(found).toEqual(cases.map(([, count]) => count))
  })

  it('refuses an outline Button and a Cancel that is not invisible', async () => {
    const eslint = new ESLint({ cwd: WEB })
    const cases = [
      ['<Button variant="outline">Edit</Button>', 1],
      ["<Button variant={on ? 'primary' : 'outline'}>Edit</Button>", 1],
      ['<Button variant="secondary">Edit</Button>', 0],
      ['<Button variant="secondary">Cancel</Button>', 1],
      ['<Button>Cancel</Button>', 1],
      ['<Button variant="invisible">Keep editing</Button>', 0],
      ['<Button variant="invisible"> Cancel </Button>', 0],
      ["<Button variant={on ? 'invisible' : 'secondary'}>Cancel</Button>", 1],
      ['<Button variant="danger">Cancel migration</Button>', 0],
      ['<Button variant={`outline`}>Edit</Button>', 1],
      ['<Button variant="secondary">{\'Cancel\'}</Button>', 1],
      ['<Button variant="invisible">{`Cancel`}</Button>', 0],
    ] as const
    const found = await Promise.all(
      cases.map(async ([jsx]) => {
        const [result] = await eslint.lintText(
          `import { Button } from '@keboola/design'\nexport const P = ({ on }: any) => ${jsx}\n`,
          { filePath: join(WEB, 'src/features/probe/Probe.tsx') },
        )
        return result?.messages.filter((m) => m.ruleId === 'agnes/button-variant').length
      }),
    )
    expect(found).toEqual(cases.map(([, count]) => count))
  })

  it('refuses a page stylesheet the baseline does not already hold', () => {
    const frozen = baseline.stylesheets as Record<string, string[]>
    const added = manifest.routes.flatMap((route) =>
      ((route as { stylesheets?: string[] }).stylesheets ?? [])
        .filter((sheet) => !PATTERN_STYLESHEETS.has(sheet))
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
