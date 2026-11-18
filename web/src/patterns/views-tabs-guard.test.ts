import { describe, expect, it } from 'vitest'

const routes = import.meta.glob(
  ['../routes/**/*.tsx', '!../routes/**/*.test.tsx', '../features/people/usePeople*Page.tsx'],
  {
    eager: true,
    query: '?raw',
    import: 'default',
  },
) as Record<string, string>

const PREDATES_THE_GUARD = new Set([
  'routes/admin/extraction.tsx',
  'routes/admin/improvement/conflicts.tsx',
  'routes/admin/improvement/health.tsx',
  'routes/admin/improvement/impact.tsx',
  'routes/admin/improvement/index.tsx',
  'routes/admin/improvement/items/index.tsx',
  'routes/admin/improvement/questions.tsx',
  'routes/admin/semantic-layer.tsx',
  'routes/certified-queries/index.tsx',
])

const DECIDED: Record<string, string> = {
  'features/people/usePeopleChartPage.tsx':
    'D82: The People chart keeps the tabs (Org chart, List) and its views (Everyone, My unit, Leads, Agents, Group, Needs fixing), which highlight on the chart.',
  'features/people/usePeopleListPage.tsx':
    'D82: The People list keeps the tabs and its views (Everyone, My unit, Leads, Agents), which filter the list.',
}

const withBoth = () =>
  Object.entries(routes)
    .filter(([, source]) => /\btabs(=\{|: )/.test(source) && /\bviews(=\{|: )/.test(source))
    .map(([path]) => path.replace('../', ''))

describe('section tabs and views', () => {
  it('never puts a views row on a page that already has section tabs (D23)', () => {
    expect(
      withBoth().filter((path) => !PREDATES_THE_GUARD.has(path) && !(path in DECIDED)),
    ).toEqual([])
  })

  it('names a decision for every page allowed both', () => {
    const both = new Set(withBoth())
    for (const [path, reason] of Object.entries(DECIDED)) {
      expect(both.has(path)).toBe(true)
      expect(reason).toMatch(/^D\d+: /)
    }
  })

  it('drops a page from the list of older offenders once it is fixed', () => {
    const both = new Set(withBoth())
    expect([...PREDATES_THE_GUARD].filter((path) => !both.has(path))).toEqual([])
  })
})
