import { readdirSync, readFileSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'
import { describe, expect, it } from 'vitest'
import { ORDERINGS as AGENT_ORDERINGS } from '../features/agents-list/model'
import { SIMPLE_ORDERINGS } from '../features/agents-list/simpleDisplay'
import { sortsFor } from '../features/artifacts-filters/Display'
import { SORT_LABELS as ARTIFACT_SORTS } from '../features/artifacts-filters/state'
import { ORDERINGS as CHAT_ORDERINGS } from '../features/chats/filter'
import { SORT_LABELS as APP_SORTS } from '../features/data-apps-index/state'
import { FLAT_ORDERINGS as PACKAGE_ORDERINGS } from '../features/data-packages-index/columns'
import { waitingDisplay } from '../features/improvement/review-display'
import { ISSUE_ORDERINGS } from '../features/issues/issueFacets'
import { DECISION_ORDERINGS } from '../features/knowledge/decisionGroups'
import { DEFINITION_ORDERINGS } from '../features/knowledge/definitionGroups'
import { MEMORY_ORDERINGS } from '../features/knowledge/memoryGroups'
import { CATALOG_ORDERINGS } from '../features/library/catalog'
import { ORDERINGS as LIBRARY_ORDERINGS } from '../features/library/state'
import { ORDERINGS as CLASSIC_LIBRARY_ORDERINGS } from '../features/library-classic/state'
import { SORT_LABELS as MCP_SORTS } from '../features/mcp-sources/catalog'
import { ORDERINGS as WORKFLOW_ORDERINGS } from '../features/workflows/columns'
import { SHARED_ORDER } from './indexDisplay'

// Every user-facing list's Display menu, in the order it shows its orderings.
// The first one is the list's default. A new list with an ordering belongs here.
const labels = (items: readonly { label: string }[]) => items.map((item) => item.label)
const artifactMenu = (search: boolean) =>
  sortsFor(search ? { q: 'x' } : {}).map((id) => ARTIFACT_SORTS[id])

const LISTS: Record<string, readonly string[]> = {
  Agents: labels(AGENT_ORDERINGS),
  'Agents (simple)': labels(SIMPLE_ORDERINGS),
  Apps: Object.values(APP_SORTS),
  Artifacts: artifactMenu(false),
  'Artifacts while searching': artifactMenu(true),
  Chats: labels(CHAT_ORDERINGS),
  Workflows: labels(WORKFLOW_ORDERINGS),
  Library: labels(LIBRARY_ORDERINGS),
  'Library (classic)': labels(CLASSIC_LIBRARY_ORDERINGS),
  Catalog: labels(CATALOG_ORDERINGS),
  'MCP sources': Object.values(MCP_SORTS),
  Decisions: labels(DECISION_ORDERINGS),
  Definitions: labels(DEFINITION_ORDERINGS),
  Memory: labels(MEMORY_ORDERINGS),
  'Improvement review': labels(waitingDisplay({}, () => {}).ordering?.items ?? []),
  'Data packages': labels(PACKAGE_ORDERINGS),
  'Issue reports': labels(ISSUE_ORDERINGS),
}

// Where every ordering menu is defined. A file that defines one and is in
// neither list fails the last test, so a new list can't skip the standard.
const CHECKED_FILES = [
  'features/agents-list/model.ts',
  'features/agents-list/simpleDisplay.ts',
  'features/artifacts-filters/state.ts',
  'features/chats/filter.ts',
  'features/data-apps-index/state.ts',
  'features/data-packages-index/columns.tsx',
  'features/improvement/review-display.ts',
  'features/issues/issueFacets.ts',
  'features/knowledge/decisionGroups.ts',
  'features/knowledge/definitionGroups.ts',
  'features/knowledge/memoryGroups.ts',
  'features/library-classic/state.ts',
  'features/library/catalog.tsx',
  'features/library/state.ts',
  'features/mcp-sources/catalog.ts',
  'features/workflows/columns.tsx',
  // A route file can't export its orderings; checked by hand: Most popular, Name.
  'routes/settings/connections.tsx',
]
// Exempt by the README: event feeds and admin inventories keep both
// directions, and an API filter list is not a menu.
const EXEMPT_FILES = [
  'features/admin-app-usage/sections.tsx',
  'features/admin-apps/model.tsx',
  'features/admin-artifacts/inventory.tsx',
  'features/admin-session-analysis/overview.tsx',
  'features/admin-sessions/columns.tsx',
  'features/admin-tables/model.ts',
  'features/me-profile/tokens.tsx',
  'features/notifications/display.ts',
  'features/wallet/assist/askAgent.ts',
]
const DEFINES_ORDERING =
  /IndexOrdering<[^>]+>\[\] *=|ORDERINGS *(:[^=]*)?= *\[|SORT_LABELS *(:[^=]*)?=|SORTS *(:[^=]*)?= *\[/

function sourceFiles(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name)
    if (statSync(path).isDirectory()) return name === 'node_modules' ? [] : sourceFiles(path)
    return /\.tsx?$/.test(name) && !/\.(test|stories)\./.test(name) ? [path] : []
  })
}

// Old names for the shared orderings, and the second direction of one.
const RETIRED =
  /recently|newest|oldest|recent activity|\b[az] ?[–→-] ?[az]\b|then name|^title$|^updated$/i

describe('ordering standard', () => {
  it.each(Object.entries(LISTS))('%s uses the shared names', (_list, menu) => {
    expect(menu.filter((label) => RETIRED.test(label))).toEqual([])
  })

  it.each(Object.entries(LISTS))('%s offers each ordering once', (_list, menu) => {
    expect(new Set(menu).size).toBe(menu.length)
  })

  it.each(Object.entries(LISTS))(
    '%s lists the shared orderings after its default, in the shared order',
    (_list, menu) => {
      const shared = menu.slice(1).filter((label) => SHARED_ORDER.includes(label))
      const expected = [...shared].sort((a, b) => SHARED_ORDER.indexOf(a) - SHARED_ORDER.indexOf(b))
      expect(shared).toEqual(expected)
      const rest = menu.slice(1).map((label) => SHARED_ORDER.includes(label))
      const firstExtra = rest.indexOf(false)
      if (firstExtra !== -1) expect(rest.slice(firstExtra)).not.toContain(true)
    },
  )

  it('knows every file that defines an ordering menu', () => {
    const root = join(__dirname, '..')
    const found = sourceFiles(root)
      .filter((path) => DEFINES_ORDERING.test(readFileSync(path, 'utf8')))
      .map((path) => relative(root, path))
    const known = new Set([...CHECKED_FILES, ...EXEMPT_FILES])
    expect(found.filter((path) => !known.has(path))).toEqual([])
  })
})
