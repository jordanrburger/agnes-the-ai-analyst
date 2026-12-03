import { readFileSync } from 'node:fs'
import { join, relative } from 'node:path'
import { beforeEach } from 'vitest'

type RawEntry = {
  test: string
  reason: string
  added: string
  expires?: string
  issue: string
  owner?: string
}

const GATING_EVENTS = new Set(['pull_request', 'merge_group'])
const DEFAULT_DAYS = 14
const SEPARATOR = ' > '
const WEB_PREFIX = 'web/'
const repoRoot = process.env.AGNES_REPO_ROOT
if (!repoRoot)
  throw new Error('AGNES_REPO_ROOT is not set; vite.config.ts sets it for every test project')
const quarantinePath = join(repoRoot, 'tests', 'quarantine.json')

function expiry(entry: RawEntry): string {
  if (entry.expires) return entry.expires
  const added = new Date(`${entry.added}T00:00:00Z`)
  added.setUTCDate(added.getUTCDate() + DEFAULT_DAYS)
  return added.toISOString().slice(0, 10)
}

function activeEntries(): RawEntry[] {
  const data = JSON.parse(readFileSync(quarantinePath, 'utf8')) as { entries: RawEntry[] }
  const today = new Date().toISOString().slice(0, 10)
  return data.entries.filter((entry) => entry.test.startsWith(WEB_PREFIX) && expiry(entry) >= today)
}

function matches(entry: RawEntry, id: string): boolean {
  return id === entry.test || id.startsWith(entry.test + SEPARATOR)
}

const gating =
  GATING_EVENTS.has(process.env.GITHUB_EVENT_NAME ?? '') || process.env.AGNES_QUARANTINE === '1'
const entries = gating ? activeEntries() : []

if (entries.length > 0) {
  beforeEach((context) => {
    const names: string[] = [context.task.name]
    for (let suite = context.task.suite; suite && suite.name; suite = suite.suite)
      names.unshift(suite.name)
    const file = relative(repoRoot, context.task.file.filepath).split('\\').join('/')
    const id = [file, ...names].join(SEPARATOR)
    const entry = entries.find((candidate) => matches(candidate, id))
    if (!entry) return
    context.skip(
      `quarantined until ${expiry(entry)} (${entry.issue}, owner ${entry.owner ?? 'default'}): ${entry.reason}`,
    )
  })
}
